"""화면 서버. 실행(이 폴더에서): .venv/bin/python app.py  →  http://127.0.0.1:8000

화면은 넷이다: 대시보드(/), 업무 처리(/work), 시뮬레이션(/simulation), 검토 에이전트 평가(/reviews).
업무 처리는 구매에서 지급까지 한 바퀴를 흐름 순서로 보여 준다: 재고 → 구매 요청 → 발주 → 입고 → 송장 → 지급 예정과 지급 실행.
  - 구매 요청: 발주 에이전트가 공급사를 골라 발주하거나 구매 담당자에게 넘긴다. 넘어온 요청은 담당자가 발주하거나 취소한다.
  - 발주서: 입고를 등록하고 공급사가 보낸 송장을 등록한다. 입고를 등록하면 그 발주서를 기다리던 보류 송장을 다시 검사한다.
  - 송장: 규칙이 승인하거나 조사 에이전트가 조사한다. 조사 에이전트의 승인은 검토 에이전트가 한 번 더 본다. 넘어온 건은 담당자가 승인하거나 반려한다.
먼저 .venv/bin/python seed.py 로 p2p.db를 만든다.
"""
import json
import re
import sqlite3
import sys
import threading
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from statistics import mean, pstdev
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote

import anthropic

import agent
import purchasing
import review as reviewer  # app.review는 담당자 결정 함수다
import rules
import run
import sim_data
import sourcing
import tools

LABEL = {"approve": "승인", "hold": "보류", "ask_supplier": "공급사 문의", "escalate": "담당자 대기", "reject": "반려",
         None: "미처리", "paid": "지급 완료"}
WHO = {"rule": "규칙", "agent": "에이전트", "human": "담당자"}
REQUEST = {"open": "발주 대기", "ordered": "발주함", "escalated": "담당자 대기", "cancelled": "취소"}
REQUEST_TAG = {"open": "None", "ordered": "approve", "escalated": "escalate", "cancelled": "reject"}
SOURCING = {"order": ("발주", "approve"), "escalate": ("담당자에게 넘김", "escalate"), "cancel": ("취소", "reject")}


def invoices():
    """송장마다 최신 결정을 붙인다. state는 지급됐으면 'paid', 아니면 최신 결정값, 결정이 없으면 None(미처리)."""
    rows = tools._rows(
        """SELECT i.id, i.invoice_no, i.invoice_date, i.total_amount, i.status, i.supplier_id, s.name AS supplier_name,
                  d.decision, d.decided_by, d.reason
           FROM invoices i JOIN suppliers s ON s.id = i.supplier_id
           LEFT JOIN decisions d ON d.id = (SELECT MAX(id) FROM decisions WHERE invoice_id = i.id)
           ORDER BY i.invoice_date, i.id"""
    )
    for row in rows:
        row["state"] = "paid" if row["status"] == "paid" else row["decision"]
    return rows


def state_of(invoice_id):
    found = [row for row in invoices() if row["id"] == invoice_id]
    if not found:
        raise ValueError(f"송장 {invoice_id}가 없습니다")
    return found[0]["state"]


def review(invoice_id, action, note):
    """담당자가 넘어온 건을 승인하거나 반려한다. 공급사 문의 중인 건도 답을 받은 뒤 여기서 닫는다."""
    if action not in ("approve", "reject"):
        raise ValueError("승인 또는 반려만 고를 수 있습니다")
    if not note.strip():
        raise ValueError("사유를 적어야 합니다")
    if state_of(invoice_id) not in ("escalate", "ask_supplier"):
        raise ValueError(f"송장 {invoice_id}는 담당자 대기나 공급사 문의 상태가 아닙니다")
    agent.record(invoice_id, {"decision": action, "reason": note.strip(), "supplier_message": "", "tool_calls": []}, "human")
    if action == "reject":  # 규칙이 반려된 송장의 청구를 중복으로 세지 않게 상태를 남긴다
        with closing(sqlite3.connect(tools.DB_PATH)) as db, db:
            db.execute("UPDATE invoices SET status = 'rejected' WHERE id = ?", (invoice_id,))


def day(text):
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"날짜는 2026-12-09처럼 적어야 합니다: {text!r}") from None


def run_one(invoice_id, settings, client=None):
    """송장 한 건을 처리한다. 조사 에이전트가 승인한 건은 검토 에이전트가 한 번 더 본다(decision-log.md 5-28, 5-29).

    검토는 화면에만 있다. run.process는 평가와 시뮬레이션이 함께 쓰므로 그대로 둔다.
    """
    decided_by, result = run.process(invoice_id, settings, client)
    if decided_by == "agent" and result["decision"] == "approve":
        reviewer.after_approve(invoice_id, settings, rules.check(invoice_id, settings)["findings"], result, client)


def reprocess(po_id, settings, client=None):
    """발주서를 기다리던 보류 송장을 다시 처리한다. (다시 처리한 송장, 실패한 송장)을 돌려준다."""
    waiting = tools._rows(
        """SELECT DISTINCT il.invoice_id FROM invoice_lines il JOIN po_lines pl ON pl.id = il.po_line_id
           WHERE pl.po_id = ? ORDER BY il.invoice_id""", po_id)
    again, failed = [], []
    for invoice_id in [row["invoice_id"] for row in waiting if state_of(row["invoice_id"]) == "hold"]:
        try:
            run_one(invoice_id, settings, client)
            again.append(invoice_id)
        except Exception:  # noqa: BLE001  모델 호출 오류. 입고나 마감은 이미 저장됐으므로 실패로 뭉뚱그리지 않고 따로 알린다
            failed.append(invoice_id)
    return again, failed


def reprocessed(again, failed):
    return ((f"보류 중이던 {', '.join(again)}을(를) 다시 처리했습니다." if again else "다시 처리한 보류 송장은 없습니다.")
            + (f" {', '.join(failed)}은(는) 에이전트 호출에 실패해 보류로 남았습니다. 송장 화면에서 다시 처리하세요." if failed else ""))


def close_order(po_id, settings, client=None):
    """더 올 입고가 없는 발주서를 닫고, 그 발주서를 기다리던 보류 송장을 다시 처리한다."""
    if tools.get_purchase_order(po_id)["status"] != "open":
        raise ValueError(f"발주서 {po_id}는 열린 상태가 아닙니다")
    with closing(sqlite3.connect(tools.DB_PATH)) as db, db:
        db.execute("UPDATE purchase_orders SET status = 'closed' WHERE id = ?", (po_id,))
    return reprocess(po_id, settings, client)


def add_receipt(po_line_id, received_date, qty, settings, client=None):
    """입고를 등록하고, 그 발주서를 기다리던 보류 송장을 다시 처리한다. (다시 처리한 송장, 실패한 송장)을 돌려준다."""
    day(received_date)
    if qty <= 0:
        raise ValueError("입고 수량은 1 이상이어야 합니다")
    line = tools._rows("SELECT pl.po_id, po.status FROM po_lines pl JOIN purchase_orders po ON po.id = pl.po_id WHERE pl.id = ?", po_line_id)
    if not line:
        raise ValueError("없는 발주 품목입니다")
    if line[0]["status"] != "open":
        raise ValueError(f"발주서 {line[0]['po_id']}는 {line[0]['status']} 상태라 입고를 등록할 수 없습니다")
    purchasing.receive(po_line_id, received_date, qty)
    return reprocess(line[0]["po_id"], settings, client)


def source(request_id, client=None):
    """구매 요청 한 건을 발주 에이전트에 맡긴다."""
    return sourcing.process(request_id, date.today().isoformat(), purchasing.load_settings(), client)


def register(po_id, invoice_no, invoice_date, form):
    """발주서 화면의 송장 등록 양식을 읽어 송장을 만든다. 수량을 적은 품목만 청구 품목이 된다."""
    known = tools._rows("SELECT id FROM po_lines WHERE po_id = ?", po_id)
    if not known:
        raise ValueError(f"발주서 {po_id}가 없습니다")
    day(invoice_date)
    lines = []
    for row in known:
        qty, price = form.get(f"qty_{row['id']}", "").strip(), form.get(f"price_{row['id']}", "").strip()
        if not qty:
            continue
        if not (qty.isdigit() and price.isdigit() and int(qty) > 0 and int(price) > 0):
            raise ValueError("청구 수량과 단가는 0보다 큰 숫자로 적어야 합니다")
        lines.append((row["id"], int(qty), int(price)))
    return purchasing.register_invoice(po_id, invoice_no, invoice_date, lines)


NOT_FOUND = {"invoice": "송장", "purchase order": "발주서", "purchase request": "구매 요청", "supplier": "공급사"}


def said(error):
    """조회 도구의 오류 글은 에이전트가 읽는 영어 그대로 둔다(평가 때와 같게). 화면에 보일 때만 우리말로 바꾼다."""
    found = re.fullmatch(r"no (invoice|purchase order|purchase request|supplier) ?(.*)", str(error))
    return f"없는 {NOT_FOUND[found[1]]}입니다: {found[2] or '(번호 없음)'}" if found else str(error)


def each_one(todo, work):
    """여러 건을 차례로 처리한다. 한 건이 실패해도 다음 건으로 간다. (결과들, 실패 안내문)을 돌려준다.

    두 건이 잇달아 실패하면 연결이나 키 문제로 보고 멈춘다. 남은 건마다 제한 시간을 다 기다리지 않기 위해서다.
    """
    done, errors, row = [], [], 0
    for each in todo:
        try:
            done.append(work(each))
            row = 0
        except Exception as error:  # noqa: BLE001  모델 호출 오류. 앞서 끝난 건은 이미 저장됐다
            errors.append(type(error).__name__)
            row += 1
            if row == 2:
                break
    left = len(todo) - len(done)
    return done, (f" {left}건은 처리하지 못해 그대로 남았습니다({errors[-1]}{', 두 건이 잇달아 실패해 멈춤' if row == 2 else ''}). 다시 누르면 남은 건만 처리합니다." if errors else "")


def process(invoice_id, settings, client=None):
    if state_of(invoice_id) not in (None, "hold"):  # 보류는 입고나 마감 뒤 재처리가 실패했을 때 다시 돌릴 수 있다
        raise ValueError(f"송장 {invoice_id}는 이미 처리됐습니다")
    run_one(invoice_id, settings, client)


# 화면 ----------------------------------------------------------------------

FONT_SHEET = "https://fonts.googleapis.com/css2?family=IBM+Plex+Sans+KR:wght@400;500;600;700&display=swap"

# 밝은 바탕, 왼쪽 메뉴, 흰 판, 초록 강조. 글꼴을 못 받아 오면(인터넷 없음) 시스템 글꼴로 보인다.
STYLE = """
html{color-scheme:light}
body{font-family:"IBM Plex Sans KR",system-ui,"Malgun Gothic",sans-serif;margin:0;background:#f3f2f1;color:#252423;line-height:1.5}
nav{position:fixed;top:0;left:0;bottom:0;width:220px;background:#fff;border-right:1px solid #e1dfdd;padding:22px 12px;box-sizing:border-box;overflow:auto}
nav .brand{font-size:1.15rem;font-weight:800;padding:0 12px 16px;letter-spacing:-.02em} nav .brand span{color:#0b7a3b} nav .brand small{display:block;font-size:.82rem;font-weight:600;color:#605e5c;letter-spacing:0}
nav a{display:block;padding:9px 12px;border-radius:6px;color:#605e5c;text-decoration:none;font-weight:600;font-size:.92rem}
nav a:hover,nav a:focus-visible{color:#252423;background:#edebe9}
main{margin-left:220px;padding:28px 32px 70px;min-height:100vh;box-sizing:border-box}
main>*{max-width:1120px}
h1{font-size:2rem;font-weight:800;letter-spacing:-.03em;margin:0 0 6px} h2{font-size:1.3rem;font-weight:700;letter-spacing:-.02em;margin:36px 0 10px;scroll-margin-top:16px}
h3{font-size:.95rem;margin:18px 0 6px;color:#605e5c}
a{color:#252423} a:hover{color:#0b7a3b} .sub{color:#605e5c;font-size:.9rem}
table{width:100%;border-collapse:collapse;background:#fff;font-size:.9rem;border-radius:8px;overflow:hidden}
th,td{border-bottom:1px solid #e1dfdd;padding:9px 12px;text-align:left;vertical-align:top}
tr:last-child td{border-bottom:0} tr:hover td{background:#f5f4f3}
th{color:#605e5c;font-weight:600;font-size:.8rem} table.inv th,table.inv td:not(:last-child){white-space:nowrap} td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
.tag{display:inline-block;padding:2px 10px;border-radius:500px;font-size:.8rem;font-weight:700}
.approve{color:#0b5a2a;background:#dff3e4}.hold{color:#6b4e00;background:#fdf0c8}.ask_supplier{color:#0f4a96;background:#dcebfd}
.escalate{color:#a4262c;background:#fbe3e4}.reject,.None,.paid{color:#4a4846;background:#e6e4e2}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:12px;margin:18px 0}
.card{background:#fff;border-radius:8px;padding:14px 16px;color:#605e5c;font-size:.88rem;font-weight:600}
.card b{display:block;font-size:2rem;font-weight:800;color:#252423;font-variant-numeric:tabular-nums} .card.due b{color:#0b7a3b}
.stock{position:relative;display:flex;gap:2px;height:14px;min-width:260px;margin:5px 0 14px}
.stock i{display:block;height:100%;border-radius:4px;min-width:3px} .stock i.hand,.key.hand{background:#257de0}.stock i.order,.key.order{background:#f47230}.stock i.asked,.key.asked{background:#00b894}
.stock u{position:absolute;top:-4px;bottom:-4px;width:2px;background:#252423;text-decoration:none}
.stock u::after{content:"안전 재고";position:absolute;top:100%;left:50%;transform:translateX(-50%);font-size:.68rem;color:#605e5c;white-space:nowrap}
.legend{font-size:.82rem;color:#605e5c;margin:0 0 8px} .key{display:inline-block;width:10px;height:10px;border-radius:2px;margin:0 5px 0 14px} .key.safe{background:#252423;width:2px;height:12px;vertical-align:-2px}
.box{background:#fff;border-radius:8px;padding:14px 18px;margin:10px 0} .box,.msg{box-sizing:border-box}
main form{margin:12px 0} button+.sub{margin-left:6px} main>details{margin-top:10px} .bill{margin-top:14px;max-width:720px;border:1px solid #c8c6c4} .bill th{background:#f3f2f1;color:#252423} .bill td{vertical-align:middle;border-color:#c8c6c4} .bill td:first-child{font-weight:600} .bill th:first-child{width:46%} .bill tr:hover td{background:none} .bill input{width:100%;box-sizing:border-box} button+button{margin-left:4px}
table.inv th:nth-child(1){width:76px} table.inv th:nth-child(2){width:92px} table.inv th:nth-child(3){width:86px} table.inv th:nth-child(4){width:96px} table.inv th:nth-child(5){width:90px} table.inv th:nth-child(6){width:92px} table.inv{table-layout:fixed}
.reason{white-space:pre-wrap} .s{display:block;position:relative;padding-left:14px;margin:0 0 7px;white-space:normal} .s:last-child{margin-bottom:0} .s::before{content:"";position:absolute;left:2px;top:.65em;width:4px;height:4px;border-radius:50%;background:#8a8886}
.why>summary{list-style:none;cursor:pointer} .why>summary::-webkit-details-marker{display:none} .why>summary b{color:#0b6a3a;font-size:.8rem;white-space:nowrap} .why>summary b::after{content:"더 보기"} .why[open]>summary span{display:none} .why[open]>summary b::after{content:"접기"} .why[open]>summary{margin-bottom:6px}
.pane{background:#faf9f8;border:1px solid #e1dfdd;border-top:3px solid #8a8886;border-radius:8px;padding:12px 16px;margin:10px 0} .pane.ok{border-top-color:#0b7a3b} .pane.stop{border-top-color:#c0392b} .pane>p{margin:10px 0 0} .pane+details,.dash+details{margin-top:4px}
pre{white-space:pre-wrap;word-break:break-all;font-size:.8rem;background:#f5f4f3;padding:10px;margin:6px 0;border-radius:6px;color:#323130}
label{display:block;margin:8px 0 3px;font-size:.85rem;font-weight:600;color:#605e5c}
input,textarea,select,button{font:inherit} ::placeholder{color:#767472} input,textarea,select{padding:7px 10px;background:#fff;color:#252423;border:1px solid #8a8886;border-radius:6px}
textarea{width:100%;box-sizing:border-box}
input,select,main form button{height:40px;box-sizing:border-box}
label input{font-size:1rem} label input,label select{font-weight:400}
button{cursor:pointer;padding:7px 16px;border:1px solid #8a8886;background:#fff;color:#252423;border-radius:6px;font-weight:700}
button:hover{border-color:#252423;background:#edebe9} button.go{background:#0b7a3b;color:#fff;border-color:#0b7a3b} button.go:hover{background:#096330}
button.no{background:#c0392b;color:#fff;border-color:#c0392b} button.no:hover{background:#a03024} button:disabled{opacity:.5;cursor:wait}
:focus-visible{outline:2px solid #252423;outline-offset:2px}
.msg{background:#fff;border-left:4px solid #0b7a3b;border-radius:6px;padding:10px 14px;margin:0 0 16px}
.empty{color:#605e5c;padding:8px 0}
.key.a0{background:#257de0}.key.a1{background:#f47230} .card small{font-weight:400} .card small .key{margin-left:0} .pair{white-space:nowrap;margin-right:8px}
.cards.wide{grid-template-columns:repeat(auto-fill,minmax(180px,1fr));margin:12px 0 6px}
.tabs{display:flex;gap:8px;flex-wrap:wrap;margin:0} .tabs a,.tabs span{padding:6px 16px;border-radius:500px;background:#e6e4e2;text-decoration:none;font-weight:600;font-size:.88rem}
.tabs span{color:#605e5c} .tabs a[aria-current]{background:#252423;color:#fff}
.dash{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:12px;align-items:start} .dash figure{margin:0 0 12px;background:#fff;border-radius:8px;padding:12px 14px}
figcaption{font-size:.9rem;font-weight:700;margin-bottom:6px} figcaption small{font-weight:400;color:#605e5c;margin-left:6px}
.cmp{display:grid;grid-template-columns:6em 1fr;gap:3px 10px;align-items:center;font-size:.85rem;color:#605e5c} .cmp span{white-space:nowrap} .cmp small{color:#605e5c}
.cmp i,td.cmpcell i{display:inline-block;height:12px;border-radius:0 4px 4px 0;margin-right:8px;vertical-align:-1px}
.cmp .grp{grid-column:1/-1;font-weight:600;margin-top:6px} .cmp .grp.on{color:#0b7a3b;font-size:1.12rem;font-weight:800}
.dash table{font-size:.82rem} .dash th,.dash td{padding:4px 8px;white-space:nowrap} td.cmpcell{width:26%}
.charts{display:grid;grid-template-columns:1fr 1fr;gap:4px 12px} .charts figure{margin:0;padding:0} .charts figcaption{font-size:.8rem;font-weight:600;margin:0}
.charts svg{width:100%;height:auto;display:block} .charts text{fill:#605e5c;font-size:10px} .charts rect{fill:transparent} .charts rect:hover{fill:#00000010}
main details table{margin-top:10px}
a.card{text-decoration:none;display:block} a.card:hover{background:#f5f4f3;color:#605e5c} a.card.on{outline:2px solid #0b7a3b}
#detail{margin:12px 0;scroll-margin-top:12px} #detail h2{margin:0 0 4px} #detail h2 small{font-size:.8rem;font-weight:400;color:#605e5c;margin-left:8px}
#detail table{background:#faf9f8;font-size:.82rem} #detail details>summary{margin:0;font-size:.85rem;font-weight:600} #detail>details>summary{margin-top:14px}
#detail td:not(.wrap),#detail th{white-space:nowrap} td.wrap{white-space:normal} #detail tr:has(+tr.more) td{border-bottom:0;padding-bottom:2px} tr.more td{padding-top:0} td small{color:#605e5c}
@media(max-width:820px){.dash{grid-template-columns:1fr}nav{position:static;width:auto;padding:12px}nav a{display:inline-block}main{margin-left:0;padding:20px 16px 60px}main>table,.bill{display:block;overflow-x:auto}.bill input{width:100%;min-width:70px;box-sizing:border-box}table.inv th:last-child{min-width:240px}}
.compare{max-width:720px;border:1px solid #e1dfdd} .rest{padding-left:18px} .box>h3{margin-top:0;color:#252423}
main.wide{padding-top:16px;padding-bottom:16px} .wide h1{font-size:1.5rem} .wide>*{max-width:none} .wide>.sub{margin:0 0 10px} .board{display:grid;grid-template-columns:repeat(15,minmax(0,1fr));gap:12px}
.board>section{background:#fff;border:1px solid #e1dfdd;border-radius:6px;padding:12px 14px;grid-column:span 5;min-width:0} .board>.kpi{grid-column:span 3} .board>.list{grid-column:span 9} .board>.items{grid-column:span 6}
.board h2{font-size:.9rem;margin:0 0 8px;letter-spacing:0} .board h2 small{font-weight:400;color:#605e5c;margin-left:6px}
.kpi b{display:block;font-size:1.7rem;font-weight:700;line-height:1.25} .kpi span,.kpi small{color:#605e5c;font-size:.82rem} .kpi span{font-weight:600}
.slicers{display:flex;gap:12px;align-items:end;flex-wrap:wrap;margin:0 0 12px} .slicers label{margin:0} .slicers select{display:block;min-width:130px;margin-top:3px} .slicers output{color:#605e5c;font-size:.85rem;padding-bottom:8px}
.slicers button{border-radius:6px;padding:7px 14px}
.row{display:grid;grid-template-columns:6.5em 1fr;gap:8px;align-items:center;width:100%;height:26px;padding:0 4px;border:0;border-radius:4px;background:none;font-weight:400;font-size:.85rem;text-align:left}
.row>span:last-child{display:flex;align-items:center;gap:6px;font-variant-numeric:tabular-nums} .row i{height:14px;border-radius:0 4px 4px 0;background:#257de0;max-width:calc(100% - 4em)}
.cols{display:flex;align-items:end;gap:2px;height:182px} .cols button{flex:1;max-width:60px;min-width:0;height:100%;display:flex;flex-direction:column;justify-content:end;align-items:center;padding:0;border:0;border-radius:4px;background:none;font-weight:400;font-size:.72rem;white-space:nowrap}
.cols i{width:min(24px,80%);background:#257de0;border-radius:4px 4px 0 0} .cols em{font-style:normal;color:#605e5c;border-top:1px solid #c8c6c4;width:100%;text-align:center;padding-top:3px}
.row:hover,.cols button:hover{background:#f3f2f1} .off i{opacity:.3} [aria-pressed=true]{font-weight:700}
.scroll{overflow:auto;height:264px} .scroll th{position:sticky;top:0;background:#fff} .board table{font-size:.83rem;border-radius:0} .board td,.board th{padding:6px 8px} .items .stock{min-width:150px}
#tip{position:fixed;z-index:9;pointer-events:none;background:#252423;color:#fff;border-radius:6px;padding:7px 10px;font-size:.82rem;white-space:pre-line;max-width:260px}
@media(max-width:1100px){.board>section,.board>.list,.board>.items{grid-column:1/-1}.board>.kpi{grid-column:span 5}} @media(max-width:560px){.board>.kpi{grid-column:1/-1}}
"""

MENU = [("/", "대시보드"), ("/work", "업무 처리"), ("/simulation", "시뮬레이션"), ("/reviews", "검토 에이전트 평가")]


# 양식을 보내면 응답이 올 때까지(에이전트는 10~20초) 단추를 잠가 두 번 누르지 못하게 한다.
# setTimeout: 누른 단추의 값이 양식에 실린 뒤에 잠근다. pageshow: 뒤로 가기로 돌아왔을 때 잠긴 채 남지 않게 한다.
# 빈 사유 칸에서 Tab을 누르면 흐린 예시("예: " 뒤)가 값으로 들어간다. 송장 번호는 예시가 실제 번호와 겹칠 수 있어 뺐다
WAIT_SCRIPT = ('<script>addEventListener("keydown",e=>{const t=e.target;if(e.key=="Tab"&&!e.shiftKey&&t.tagName=="TEXTAREA"&&t.placeholder&&!t.value){'
               'e.preventDefault();t.value=t.placeholder.replace(/^예: /,"")}});'
               'addEventListener("submit",e=>{if(e.submitter)e.submitter.textContent="처리 중…";'
               'setTimeout(()=>document.querySelectorAll("button").forEach(b=>b.disabled=true))});'
               'addEventListener("pageshow",e=>{if(e.persisted||sessionStorage.stale){delete sessionStorage.stale;location.reload()}});'
               # 상세 화면의 돌아가기: 들어올 때의 이력 위치와 화면을 기억해 두고, 양식을 몇 번 낸 뒤에도 그 화면의 그 자리로 돌아간다
               '(()=>{const a=document.querySelector("a.back");if(!a)return;const k="from:"+location.pathname;let r="";'
               'try{r=new URL(document.referrer).pathname}catch(e){}'
               'if(document.referrer.startsWith(location.origin)&&r!=location.pathname)sessionStorage[k]=history.length+"|"+r;'
               'const[n,p]=(sessionStorage[k]||"").split("|");if(!+n||+n>history.length)return;'
               'a.textContent="← "+({"/":"대시보드로","/work":"업무 처리로"}[p]||"이전 화면으로");'
               'a.addEventListener("click",e=>{e.preventDefault();sessionStorage.stale=1;history.go(n-history.length-1)})})()</script>')


def who(row):
    """결정한 쪽의 이름. 검토 에이전트의 줄은 DB에 agent로 남으므로 머리말로 가린다."""
    return "검토 에이전트" if (row["reason"] or "").startswith(reviewer.MARK) else WHO.get(row["decided_by"], "")


def tag(state):
    return f'<span class="tag {state}">{LABEL[state]}</span>'


def won(amount):
    return f"{amount:,}원"


def layout(title, body, message="", wide=False):
    note = f'<p class="msg" role="status">{escape(message)}</p>' if message else ""
    menu = "".join(f'<a href="{href}">{label}</a>' for href, label in MENU)
    return (f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{escape(title)}</title><link rel="stylesheet" href="{FONT_SHEET}"><style>{STYLE}</style></head><body>'
            f'<nav aria-label="메뉴"><div class="brand">구매<span>–</span>지급<small>에이전트 시스템</small></div>{menu}</nav>'
            f"<main{' class=\"wide\"' if wide else ''}>{note}{body}</main>{WAIT_SCRIPT}</body></html>")


def invoice_table(rows, empty):
    if not rows:
        return f'<p class="empty">{empty}</p>'
    body = "".join(
        f'<tr><td><a href="/invoice/{escape(row["id"])}">{escape(row["id"])}</a></td><td>{escape(row["supplier_name"])}</td>'
        f'<td>{escape(row["invoice_date"])}</td><td class="n">{won(row["total_amount"])}</td><td>{tag(row["state"])}</td>'
        f'<td>{who(row)}</td><td>{preview(row["reason"] or "")}</td></tr>'
        for row in rows
    )
    return ('<table class="inv"><tr><th>송장</th><th>공급사</th><th>송장일</th><th class="n">합계</th><th>상태</th><th>결정한 쪽</th><th>근거</th></tr>'
            f"{body}</table>")


def stock_bar(row):
    """재고·발주 잔량·요청 중을 이어 붙인 막대와 안전 재고 선. 품목마다 단위가 달라 길이는 그 품목 안에서의 비율이다."""
    scale = max(row["on_hand"] + row["on_order"] + row["requested"], row["safety_stock"] * 1.25, 1)
    parts = "".join(f'<i class="{kind}" style="width:{100 * row[key] / scale:.1f}%" title="{label} {row[key]:,} {escape(row["unit"])}"></i>'
                    for kind, key, label in (("hand", "on_hand", "재고"), ("order", "on_order", "발주 잔량"), ("asked", "requested", "요청 중")) if row[key])
    return (f'<div class="stock" role="img" aria-label="재고 {row["on_hand"]:,}, 발주 잔량 {row["on_order"]:,}, 요청 중 {row["requested"]:,}, 안전 재고 {row["safety_stock"]:,}">'
            f'{parts}<u style="left:{100 * row["safety_stock"] / scale:.1f}%" title="안전 재고 {row["safety_stock"]:,} {escape(row["unit"])}"></u></div>')


# 막대를 누르거나 위의 목록에서 고르면 나머지가 그 조건으로 걸러진다. 누른 그림은 제 조건을 빼고 세어 다른 막대도 남는다.
# 고른 조건은 주소의 # 뒤에 남아, 송장 화면에 갔다가 뒤로 와도 그대로다.
DASH_SCRIPT = """<script>
const {rows, states} = JSON.parse(document.getElementById("data").textContent), $ = id => document.getElementById(id), tip = $("tip");
const pick = Object.fromEntries(new URLSearchParams(location.hash.slice(1)));
const el = (tag, text, cls) => { const e = document.createElement(tag); if (text != null) e.textContent = text; if (cls) e.className = cls; return e; };
const won = n => n.toLocaleString() + "원", man = n => Math.round(n / 1e4).toLocaleString() + "만";
const sum = list => list.reduce((total, row) => total + row.amount, 0);
const slice = skip => rows.filter(row => Object.entries(pick).every(([key, value]) => key === skip || row[key] === value));
const exceptions = list => { const done = list.filter(row => row.first); return [done.filter(row => row.first === "agent").length, done.length]; };
function toggle(key, value) { if (!value || pick[key] === value) delete pick[key]; else pick[key] = value; tip.hidden = true; draw(); }
function mark(key, value, cls, text) {
  const b = el("button", null, cls + (pick[key] && pick[key] !== value ? " off" : ""));
  b.type = "button"; b.dataset.mark = key + value; b.setAttribute("aria-pressed", pick[key] === value); b.setAttribute("aria-label", text.replace("\\n", ", "));
  b.onclick = () => { toggle(key, value); document.querySelector(`[data-mark="${CSS.escape(key + value)}"]`)?.focus({preventScroll: true}); tip.hidden = true; };
  const show = (x, y) => { tip.textContent = text; tip.hidden = false; tip.style.left = Math.min(x + 14, innerWidth - tip.offsetWidth - 8) + "px"; tip.style.top = Math.min(y + 14, innerHeight - tip.offsetHeight - 8) + "px"; };
  b.onpointermove = e => show(e.clientX, e.clientY); b.onfocus = () => { const box = b.getBoundingClientRect(); show(box.left, box.bottom); }; b.onpointerleave = b.onblur = () => tip.hidden = true;
  return b;
}
function bars(id, key, list) {  // list: [값, 이름, 길이(0~1), 막대 끝 글, 설명]
  $(id).replaceChildren(...list.map(([value, name, size, label, text]) => {
    const b = mark(key, value, "row", text), track = el("span"), bar = el("i");
    bar.style.width = 100 * size + "%"; track.append(bar, label); b.append(el("span", name), track); return b;
  }));
}
function draw() {
  for (const key of ["supplier", "month", "state"]) $(key).value = pick[key] || "";
  history.replaceState(null, "", "#" + new URLSearchParams(pick));
  const now = slice(), due = now.filter(row => row.due), count = state => now.filter(row => row.state === state);
  const [bad, done] = exceptions(now), waiting = count("escalate");
  $("count").textContent = `송장 ${now.length}건` + (pick.week ? ` · 지급 예정 ${pick.week} 주` : "");
  const kpi = (id, value, note) => { $(id).querySelector("b").textContent = value; $(id).querySelector("small").textContent = note; };
  kpi("k1", man(sum(now)) + "원", `${now.length}건`);
  kpi("k2", count("None").length + "건", man(sum(count("None"))) + "원");
  kpi("k3", waiting.length + "건", man(sum(waiting)) + "원");
  kpi("k4", done ? Math.round(100 * bad / done) + "%" : "–", `처리한 ${done}건 중 ${bad}건`);
  kpi("k5", man(sum(due)) + "원", `${due.length}건`);
  let list = slice("state"), top = Math.max(1, ...states.map(([state]) => list.filter(row => row.state === state).length));
  bars("by-state", "state", states.map(([state, name]) => { const mine = list.filter(row => row.state === state); return [state, name, mine.length / top, mine.length, `${name} ${mine.length}건\\n${won(sum(mine))}`]; }));
  list = slice("supplier");
  bars("by-supplier", "supplier", [...new Set(rows.map(row => row.supplier))].map(name => {
    const [bad, done] = exceptions(list.filter(row => row.supplier === name)), rate = done ? bad / done : 0;
    return [name, name, rate, done ? Math.round(100 * rate) + "%" : "처리 없음", `${name}\\n처리한 ${done}건 중 예외 ${bad}건`];
  }));
  list = slice("week").filter(row => row.due);
  const weeks = [];
  if (list.length) for (let day = new Date(list.map(row => row.week).sort()[0]), end = list.map(row => row.week).sort().pop(); ; day.setUTCDate(day.getUTCDate() + 7)) { weeks.push(day.toISOString().slice(0, 10)); if (weeks.at(-1) >= end) break; }
  const high = Math.max(1, ...weeks.map(week => sum(list.filter(row => row.week === week))));
  $("by-week").replaceChildren(...weeks.map(week => {
    const mine = list.filter(row => row.week === week), total = sum(mine), b = mark("week", week, "", `${week} 주\\n${won(total)}, ${mine.length}건`), bar = el("i");
    bar.style.height = 140 * total / high + "px"; b.append(total ? man(total) : "", bar, el("em", week.slice(5).replace("-", "/"))); return b;
  }));
  if (!weeks.length) $("by-week").append(el("p", "지급할 송장이 없습니다. 송장이 승인되면 나타납니다.", "empty"));
  $("rows").replaceChildren(...now.map(row => {
    const tr = el("tr"), link = el("a", row.id), id = el("td"), state = el("td"); link.href = "/invoice/" + row.id; id.append(link);
    state.append(el("span", Object.fromEntries(states)[row.state], "tag " + row.state));
    tr.append(id, el("td", row.supplier), el("td", row.date), el("td", won(row.amount), "n"), state, el("td", row.due || "")); return tr;
  }));
  if (!now.length) { const td = el("td", "조건에 맞는 송장이 없습니다."); td.colSpan = 6; const tr = el("tr"); tr.append(td); $("rows").append(tr); }
}
for (const key of ["supplier", "month", "state"]) $(key).onchange = e => { delete pick[key]; toggle(key, e.target.value); };
$("reset").onclick = () => { for (const key in pick) delete pick[key]; draw(); };
draw();
</script>"""


def page_dashboard():
    """송장을 한눈에 보는 첫 화면. 거르고 세는 일은 화면의 스크립트가 하고, 여기서는 송장마다 한 줄씩 넘긴다."""
    due = {row["id"]: row["due"] for row in purchasing.payment_schedule()}
    first = {row["invoice_id"]: row["decided_by"] for row in tools._rows("SELECT invoice_id, decided_by FROM decisions WHERE id IN (SELECT MIN(id) FROM decisions GROUP BY invoice_id)")}
    rows = [{"id": row["id"], "supplier": row["supplier_name"], "date": row["invoice_date"], "month": row["invoice_date"][:7], "state": str(row["state"]),
             "amount": row["total_amount"], "first": first.get(row["id"]),
             "due": day and day.isoformat(), "week": day and (day - timedelta(days=day.weekday())).isoformat()}
            for row in reversed(invoices()) for day in [due.get(row["id"])]]
    states = [(str(state), LABEL[state]) for state in (None, "escalate", "hold", "ask_supplier", "approve", "paid", "reject")]
    data = json.dumps({"rows": rows, "states": states}, ensure_ascii=False).replace("<", "\\u003c")   # </script>가 든 값이 화면을 깨지 않게
    choose = lambda key, label, options: (f'<label>{label}<select id="{key}"><option value="">전체</option>'  # noqa: E731
                                          + "".join(f'<option value="{escape(value)}">{escape(name)}</option>' for value, name in options) + "</select></label>")
    same = lambda key: [(value, value) for value in sorted({row[key] for row in rows})]  # noqa: E731
    kpis = "".join(f'<section class="kpi" id="k{n}"><span>{label}</span><b></b><small></small></section>'
                   for n, label in enumerate(("송장 금액", "미처리 송장", "담당자 대기", "예외 비율", "지급 예정액"), 1))
    stock = "".join(f'<tr><td>{escape(row["part_no"])} {escape(row["name"])}</td><td>{stock_bar(row)}</td><td>{"<span class=\"tag escalate\">부족</span>" if row["short"] else ""}</td></tr>'
                    for row in purchasing.stock_status())
    return layout("구매–지급 대시보드", (
        '<h1>구매–지급 대시보드</h1>'
        f'<div class="slicers">{choose("supplier", "공급사", same("supplier"))}{choose("month", "송장월", same("month"))}{choose("state", "상태", states)}'
        '<button type="button" id="reset">초기화</button><output id="count"></output></div>'
        f'<div class="board">{kpis}'
        '<section><h2>상태별 송장 <small>건수</small></h2><div id="by-state"></div></section>'
        '<section><h2>공급사별 예외 비율 <small>처리한 송장 중 에이전트로 넘어간 비율</small></h2><div id="by-supplier"></div></section>'
        '<section><h2>주별 지급 예정액 <small>원, 월요일 기준</small></h2><div id="by-week" class="cols"></div></section>'
        '<section class="items"><h2>재고</h2><p class="legend"><span class="key hand" style="margin-left:0"></span>재고<span class="key order"></span>발주 잔량'
        f'<span class="key asked"></span>요청 중<span class="key safe"></span>안전 재고</p><table>{stock}</table></section>'
        '<section class="list"><h2>송장</h2><div class="scroll" tabindex="0"><table><thead><tr><th>송장</th><th>공급사</th><th>송장일</th><th class="n">합계</th><th>상태</th><th>지급 예정일</th></tr></thead>'
        '<tbody id="rows"></tbody></table></div></section></div>'
        f'<div id="tip" role="status" hidden></div><script type="application/json" id="data">{data}</script>{DASH_SCRIPT}'), wide=True)


def page_work(message=""):
    rows = invoices()
    by = lambda state: [row for row in rows if row["state"] == state]  # noqa: E731
    requests = tools._rows(
        """SELECT pr.id, i.part_no, i.name, pr.qty, i.unit, pr.need_by, pr.status, pr.po_id
           FROM purchase_requests pr JOIN items i ON i.id = pr.item_id ORDER BY pr.id DESC""")
    waiting = [row for row in requests if row["status"] == "open"]
    counts = [(sum(row["status"] == "escalated" for row in requests), "넘어온 구매 요청"), (len(waiting), "발주 대기 요청"),
              (len(by("escalate")), "송장 담당자 대기"), (len(by("hold")), "보류 송장"), (len(by("ask_supplier")), "공급사 문의"), (len(by(None)), "미처리 송장")]
    # 할 일만 센다. 끝난 건(승인, 반려)은 대시보드의 송장 목록에 있다.
    cards = "".join(f'<div class="card{" due" if n else ""}"><b>{n}</b>{label}</div>' for n, label in counts)
    todo = by(None)
    stock_rows = "".join(
        f'<tr><td>{escape(row["part_no"])} {escape(row["name"])}</td><td>{stock_bar(row)}</td><td class="n">{row["on_hand"]:,}</td><td class="n">{row["on_order"]:,}</td>'
        f'<td class="n">{row["requested"]:,}</td><td class="n">{row["safety_stock"]:,}</td>'
        f'<td>{"<span class=\"tag escalate\">부족</span>" if row["short"] else ""}</td></tr>'
        for row in purchasing.stock_status()
    )
    request_rows = "".join(
        f'<tr><td><a href="/request/{row["id"]}">PR-{row["id"]}</a></td><td>{escape(row["part_no"])} {escape(row["name"])}</td>'
        f'<td class="n">{row["qty"]:,} {escape(row["unit"])}</td><td>{escape(row["need_by"])}</td>'
        f'<td><span class="tag {REQUEST_TAG[row["status"]]}">{REQUEST[row["status"]]}</span></td>'
        f'<td>{order_link(row["po_id"]) if row["po_id"] else ""}</td></tr>'
        for row in requests
    )
    source_all = ('<form method="post" action="/source-all"><p><button>발주 대기 요청 모두 발주 에이전트에 맡기기</button> '
                  '<span class="sub">(과금)</span></p></form>') if waiting else ""
    orders = tools._rows(
        """SELECT po.id, s.name AS supplier_name, po.order_date, i.part_no, i.name, i.unit, pl.qty,
                  (SELECT COALESCE(SUM(r.qty), 0) FROM receipts r WHERE r.po_line_id = pl.id) AS received
           FROM purchase_orders po JOIN suppliers s ON s.id = po.supplier_id JOIN po_lines pl ON pl.po_id = po.id
           JOIN items i ON i.id = pl.item_id WHERE po.status = 'open' ORDER BY po.order_date DESC, po.id, pl.id""")
    order_rows = "".join(
        f'<tr><td>{order_link(row["id"])}</td><td>{escape(row["supplier_name"])}</td><td>{escape(row["order_date"])}</td>'
        f'<td>{escape(row["part_no"])} {escape(row["name"])}</td><td class="n">{row["qty"]:,} {escape(row["unit"])}</td><td class="n">{row["received"]:,}</td></tr>'
        for row in orders
    )
    schedule = purchasing.payment_schedule()
    pay_rows = "".join(
        f'<tr><td><a href="/invoice/{escape(row["id"])}">{escape(row["id"])}</a></td><td>{escape(row["supplier_name"])}</td>'
        f'<td>{escape(row["payment_terms"] or "")}</td><td>{row["due"] or "조건 확인 필요"}{' <span class="tag hold">예정일 지남</span>' if row["due"] and row["due"] < date.today() else ""}</td><td class="n">{won(row["total_amount"])}</td></tr>'
        for row in schedule
    )
    paid_rows = "".join(
        f'<tr><td><a href="/invoice/{escape(row["id"])}">{escape(row["id"])}</a></td><td>{escape(row["supplier_name"])}</td>'
        f'<td>{escape(row["paid_date"])}</td><td class="n">{won(row["total_amount"])}</td></tr>'
        for row in purchasing.payments()
    )
    run_all = ('<form method="post" action="/process-all"><button>미처리 송장 모두 처리</button> '
               '<span class="sub">(불일치 건만 과금)</span></form>') if todo else ""
    queues = "".join(f"<h3>{title}</h3>{invoice_table(by(state), '')}" for state, title in (
        ("escalate", "담당자 처리함"), ("hold", "보류 중 (입고를 기다림)"), ("ask_supplier", "공급사 문의"), (None, "미처리")) if by(state))
    body = (
        "<h1>업무 처리</h1>"
        f'<div class="cards">{cards}</div>'
        '<h2>1. 재고와 구매 요청</h2>'
        + ('<p class="legend"><span class="key hand" style="margin-left:0"></span>재고<span class="key order"></span>발주 잔량<span class="key asked"></span>요청 중</p>'
           f'<table><tr><th>품목</th><th>한눈에 보기</th><th class="n">재고</th><th class="n">발주 잔량</th><th class="n">요청 중</th><th class="n">안전 재고</th><th></th></tr>{stock_rows}</table>'
           '<form method="post" action="/check-stock"><p><button>재고 점검</button></p></form>' if stock_rows
           else '<p class="empty">재고를 관리하는 품목이 없습니다.</p>')
        + (f'<table><tr><th>요청</th><th>품목</th><th class="n">수량</th><th>필요일</th><th>상태</th><th>발주서</th></tr>{request_rows}</table>{source_all}' if request_rows
           else '<p class="empty">구매 요청이 없습니다.</p>')
        + '<h2>2. 발주서와 입고</h2>'
        + (f'<table><tr><th>발주서</th><th>공급사</th><th>발주일</th><th>품목</th><th class="n">발주 수량</th><th class="n">입고 합계</th></tr>{order_rows}</table>' if order_rows
           else '<p class="empty">열린 발주서가 없습니다.</p>')
        + "<h2>3. 송장</h2>" + (queues or '<p class="empty">처리할 송장이 없습니다.</p>') + run_all +
        '<h2>4. 지급 예정</h2>'
        + (f'<p class="sub">합계 {won(sum(row["total_amount"] for row in schedule))}</p>'
           f'<table><tr><th>송장</th><th>공급사</th><th>지급 조건</th><th>지급 예정일</th><th class="n">금액</th></tr>{pay_rows}</table>'
           '<form method="post" action="/pay"><p><input type="date" name="as_of" aria-label="기준일" value="' + date.today().isoformat() + '"> '
           '<button>기준일까지 예정된 송장 지급</button></p></form>' if schedule
           else '<p class="empty">지급할 송장이 없습니다.</p>')
        + (f'<h3>지급 내역</h3><table><tr><th>송장</th><th>공급사</th><th>지급일</th><th class="n">금액</th></tr>{paid_rows}</table>' if paid_rows else "")
    )
    return layout("업무 처리", body, message)


def order_link(po_id):
    return f'<a href="/order/{escape(po_id)}">{escape(po_id)}</a>'


def sentences(text):
    """모델이 한 문단으로 쓴 근거를 문장마다 점을 찍어 따로 보여 준다. 저장된 글은 바꾸지 않는다."""
    return "".join(f'<span class="s">{escape(part)}</span>' for part in re.split(r"(?<=[.]) +|\s*\n\s*", (text or "").strip()) if part)


def preview(text):
    """표 안의 근거: 긴 글은 앞 90자만 보이고, 누르면 문장별 전문이 펼쳐진다."""
    if len(text) <= 90:
        return escape(text)
    return f'<details class="why"><summary><span>{escape(text[:90])}… </span><b></b></summary>{sentences(text)}</details>'


def trail_box(label, state, row):
    """결정 기록 한 건: 누가, 무엇을, 왜, 무엇을 조회하고."""
    calls = json.loads(row["tool_calls"] or "[]")
    looked = "".join(f"<pre>{escape(call['tool'])}({escape(json.dumps(call['input'], ensure_ascii=False))})\n→ {escape(str(call['result']))}</pre>"
                     for call in calls)
    return (f'<div class="box"><span class="tag {state}">{label}</span> <b>{who(row)}</b> <span class="sub">{escape(row["created_at"])} (UTC)</span>'
            f'<p class="reason">{sentences(row["reason"])}</p>'
            + (f'<p><b>공급사 문의 초안</b></p><p class="reason">{escape(row["supplier_message"])}</p>' if row.get("supplier_message") else "")
            + (f"<details><summary>조회한 자료 {len(calls)}건</summary>{looked}</details>" if calls else "") + "</div>")


def page_request(request_id, message=""):
    try:
        request = sourcing._request(int(request_id))
    except ValueError:
        raise ValueError(f"구매 요청 {request_id}가 없습니다") from None
    po_id = tools._rows("SELECT po_id FROM purchase_requests WHERE id = ?", request["id"])[0]["po_id"]
    try:
        options = sourcing.get_supplier_options(request["id"], date.today().isoformat())
    except ValueError as error:
        options = str(error)
    if isinstance(options, list):
        rates = {row["supplier_id"]: sourcing.get_supplier_history(row["supplier_id"]) for row in options}
        yes = lambda ok: "맞춤" if ok else "못 맞춤"  # noqa: E731
        option_rows = "".join(
            f'<tr><td>{escape(row["supplier_name"])}</td><td class="n">{"없음" if row["unit_price"] is None else won(row["unit_price"])}</td>'
            f'<td class="n">{"" if row["order_total"] is None else won(row["order_total"])}</td>'
            f'<td>{escape(row["earliest_delivery"])} ({yes(row["meets_need_by"])})</td><td>{row["min_order_qty"]:,} ({yes(row["meets_min_order_qty"])})</td>'
            f'<td class="n">{rates[row["supplier_id"]]["invoice_count"]}건 중 {rates[row["supplier_id"]]["ask_supplier_count"]}건</td>'
            f'<td>{"후보" if row["eligible"] else "후보 아님"}</td></tr>'
            for row in options
        )
        table = (
                 '<table><tr><th>공급사</th><th class="n">계약 단가</th><th class="n">발주 금액</th><th>가장 빠른 입고일</th><th>최소 발주 수량</th>'
                 f'<th class="n">송장 이력 (공급사 문의)</th><th></th></tr>{option_rows}</table>')
    else:
        table = f'<p class="empty">공급사 조건을 계산하지 못했습니다: {escape(options)}</p>'
    trail = "".join(trail_box(*SOURCING[row["decision"]], row) for row in
                    tools._rows("SELECT * FROM sourcing_decisions WHERE request_id = ? ORDER BY id", request["id"]))
    action = ""
    if request["status"] == "open":
        action = (f'<form method="post" action="/source"><input type="hidden" name="request_id" value="{request["id"]}">'
                  '<p><button class="go">발주 에이전트에 맡기기</button> <span class="sub">(과금)</span></p></form>')
    elif request["status"] == "escalated":
        choices = "".join(f'<option value="{escape(row["supplier_id"])}">{escape(row["supplier_name"])}</option>'
                          for row in (options if isinstance(options, list) else []) if row["unit_price"] is not None)
        action = (f'<h2>구매 담당자 결정</h2><form class="box" method="post" action="/request-review"><input type="hidden" name="request_id" value="{request["id"]}">'
                  + (f'<label for="supplier">발주할 공급사</label><select id="supplier" name="supplier_id">{choices}</select>' if choices else "")
                  + '<label for="note">사유 (필수)</label><textarea id="note" name="note" rows="2" required placeholder="예: 납기를 맞추는 공급사로 정함. 단가 차이는 승인받음"></textarea><p>'
                  + ('<button class="go" name="action" value="order">이 공급사에 발주</button> ' if choices else "")
                  + '<button class="no" name="action" value="cancel">요청 취소</button></p></form>')
    body = (
        f'<p><a class="back" href="/work">← 업무 처리로</a></p><h1>구매 요청 PR-{request["id"]} <span class="tag {REQUEST_TAG[request["status"]]}">{REQUEST[request["status"]]}</span></h1>'
        f'<p class="sub">{escape(request["part_no"])} {escape(request["item_name"])} · 수량 {request["qty"]:,} {escape(request["unit"])} · 필요일 {escape(request["need_by"])}'
        + (f" · 발주서 {order_link(po_id)}" if po_id else "") + "</p>"
        f"<h2>공급사와 조건</h2>{table}{action}"
        f"<h2>처리 이력</h2>{trail or '<p class=\"empty\">아직 처리하지 않았습니다.</p>'}"
    )
    return layout(f"구매 요청 PR-{request['id']}", body, message)


def page_order(po_id, message=""):
    order = tools.get_purchase_order(po_id)
    received = tools._rows(
        "SELECT r.po_line_id, r.received_date, r.qty FROM receipts r JOIN po_lines pl ON pl.id = r.po_line_id"
        " WHERE pl.po_id = ? ORDER BY r.received_date, r.id", po_id)
    hidden = f'<input type="hidden" name="po_id" value="{escape(po_id)}">'
    lines = bill = ""
    for line in order["lines"]:
        number = line["po_line_id"]
        mine = [row for row in received if row["po_line_id"] == number]
        total = sum(row["qty"] for row in mine)
        history = ", ".join(f'{row["received_date"]} {row["qty"]:,}' for row in mine) or "없음"
        form = ""
        if order["status"] == "open":
            form = (f'<form method="post" action="/receipt">{hidden}<input type="hidden" name="po_line_id" value="{number}">'
                    f'<label for="d{number}">입고일</label><input id="d{number}" type="date" name="received_date" value="{date.today()}" required>'
                    f'<label for="q{number}">입고 수량</label><input id="q{number}" type="number" name="qty" min="1" required> '
                    "<button>입고 등록</button></form>")
        lines += (f'<div class="box">{escape(line["part_no"])} {escape(line["item_name"])} · 발주 {line["qty"]:,} {escape(line["unit"])} × {won(line["unit_price"])}'
                  f" · 입고 합계 {total:,} ({history}){form}</div>")
        bill += (f'<tr><td>{escape(line["part_no"])} {escape(line["item_name"])}</td>'
                 f'<td><input aria-label="청구 수량" type="number" name="qty_{number}" min="1" value="{total or ""}"></td>'
                 f'<td><input aria-label="청구 단가(원)" type="number" name="price_{number}" min="1" value="{line["unit_price"]}"></td></tr>')
    billed = tools._rows(
        """SELECT DISTINCT il.invoice_id FROM invoice_lines il JOIN po_lines pl ON pl.id = il.po_line_id
           WHERE pl.po_id = ? ORDER BY il.invoice_id""", po_id)
    mine = {row["invoice_id"] for row in billed}
    request = tools._rows("SELECT id FROM purchase_requests WHERE po_id = ?", po_id)
    body = (
        f'<p><a class="back" href="/work">← 업무 처리로</a></p><h1>발주서 {escape(po_id)}</h1>'
        f'<p class="sub">{escape(order["supplier_name"])} · 발주일 {escape(order["order_date"])} · 상태 {escape(order["status"])}'
        + (f' · <a href="/request/{request[0]["id"]}">구매 요청 PR-{request[0]["id"]}</a>' if request else "") + "</p>"
        f"<h2>품목과 입고</h2>{lines}"
        + (f'<form method="post" action="/close-order">{hidden}<button>입고 마감</button> '
           '<span class="sub">(불일치 건만 과금)</span></form>' if order["status"] == "open" else "") +
        f"<h2>이 발주서의 송장</h2>{invoice_table([row for row in invoices() if row['id'] in mine], '아직 송장이 없습니다.')}"
        f'<h2>송장 등록</h2><form class="box" method="post" action="/register">{hidden}'
        '<p class="sub">수량을 비운 품목은 청구하지 않은 것으로 본다.</p>'
        '<label for="no">공급사 송장 번호</label><input id="no" name="invoice_no" required placeholder="예: DS-2612-058">'
        f'<label for="day">송장일</label><input id="day" type="date" name="invoice_date" value="{date.today()}" required>'
        f'<table class="bill"><tr><th>품목</th><th>청구 수량</th><th>청구 단가(원)</th></tr>{bill}</table><p><button>송장 등록</button></p></form>'
    )
    return layout(f"발주서 {po_id}", body, message)


def page_invoice(invoice_id, message=""):
    invoice = tools.get_invoice(invoice_id)
    state = state_of(invoice_id)
    supplier = tools._rows("SELECT name, payment_terms FROM suppliers WHERE id = ?", invoice["supplier_id"])[0]
    lines = "".join(
        f'<tr><td>{order_link(line["po_id"])}</td><td>{escape(line["part_no"])} {escape(line["item_name"])}</td>'
        f'<td class="n">{line["qty"]:,} {escape(line["unit"])}</td><td class="n">{won(line["unit_price"])}</td></tr>'
        for line in invoice["lines"]
    )
    orders = ""
    for po_id in dict.fromkeys(line["po_id"] for line in invoice["lines"]):
        order = tools.get_purchase_order(po_id)
        received = tools._rows(
            "SELECT r.po_line_id, r.received_date, r.qty FROM receipts r JOIN po_lines pl ON pl.id = r.po_line_id"
            " WHERE pl.po_id = ? ORDER BY r.received_date, r.id", po_id)
        for line in order["lines"]:
            mine = [row for row in received if row["po_line_id"] == line["po_line_id"]]
            history = ", ".join(f'{row["received_date"]} {row["qty"]:,}' for row in mine) or "없음"
            form = ""
            if order["status"] == "open":
                form = (f'<form method="post" action="/receipt"><input type="hidden" name="invoice_id" value="{escape(invoice_id)}">'
                        f'<input type="hidden" name="po_line_id" value="{line["po_line_id"]}">'
                        f'<label for="d{line["po_line_id"]}">입고일</label><input id="d{line["po_line_id"]}" type="date" name="received_date" value="{date.today()}" required>'
                        f'<label for="q{line["po_line_id"]}">입고 수량</label><input id="q{line["po_line_id"]}" type="number" name="qty" min="1" required> '
                        "<button>입고 등록</button></form>")
            orders += (f'<div class="box"><b>{escape(po_id)}</b> · {escape(order["supplier_name"])} · 발주일 {escape(order["order_date"])} · 상태 {escape(order["status"])}<br>'
                       f'{escape(line["part_no"])} 발주 {line["qty"]:,} × {won(line["unit_price"])} · 입고 합계 {sum(row["qty"] for row in mine):,} ({history}){form}</div>')
    decisions = tools._rows("SELECT * FROM decisions WHERE invoice_id = ? ORDER BY id", invoice_id)
    trail = "".join(trail_box(LABEL[row["decision"]], row["decision"], row) for row in decisions)
    action = ""
    if state in ("escalate", "ask_supplier"):
        action = (f'<h2>{"담당자 결정" if state == "escalate" else "공급사 답을 받은 뒤 닫기"}</h2><form class="box" method="post" action="/review"><input type="hidden" name="invoice_id" value="{escape(invoice_id)}">'
                  '<label for="note">사유 (필수)</label><textarea id="note" name="note" rows="2" required placeholder="'
                  + ("예: 발주서와 입고 기록을 직접 확인함. 차이는 공급사와 합의한 금액" if state == "escalate" else "예: 공급사가 입고된 수량으로 정정 송장을 보내기로 함") + '"></textarea><p>'
                  '<button class="go" name="action" value="approve">승인</button> <button class="no" name="action" value="reject">반려</button></p></form>')
    elif state in (None, "hold"):
        action = (f'<form method="post" action="/process"><input type="hidden" name="invoice_id" value="{escape(invoice_id)}">'
                  f'<button>{"이 송장 처리" if state is None else "다시 처리"}</button> <span class="sub">(불일치 건만 과금)</span></form>')
    body = (
        f'<p><a class="back" href="/work">← 업무 처리로</a></p><h1>{escape(invoice_id)} {tag(state)}</h1>'
        f'<p class="sub">{escape(supplier["name"])} · 송장 번호 {escape(invoice["invoice_no"])} · 송장일 {escape(invoice["invoice_date"])} · '
        f'합계 {won(invoice["total_amount"])} · 지급 조건 {escape(supplier["payment_terms"] or "없음")}</p>'
        f'<table><tr><th>발주서</th><th>품목</th><th class="n">청구 수량</th><th class="n">청구 단가</th></tr>{lines}</table>'
        f"<h2>발주서와 입고</h2>{orders}{action}"
        f"<h2>처리 이력</h2>{trail or '<p class=\"empty\">아직 처리하지 않았습니다.</p>'}"
    )
    return layout(invoice_id, body, message)


SIM_DIR = Path(__file__).resolve().parent / "sim_results"
SIM_ROWS = [("stockout_days", "재고가 바닥난 품목·일"), ("purchase_cost", "구매 금액(원)"), ("orders", "발주 건수"), ("invoices", "송장"), ("exception_invoices", "예외 송장"),
            ("human_touches", "사람 손이 간 횟수"), ("avg_days_to_approve", "승인까지 평균 일수"), ("wrong_decisions", "틀린 송장 결정"), ("overpaid", "잘못 승인한 금액(원)"),
            ("warnings", "발주하며 담당자에게 경고를 남긴 횟수"), ("sourcing_calls", "발주 에이전트 호출"), ("invoice_calls", "조사 에이전트 호출")]
SIM_COLORS = ("#257de0", "#f47230")  # 두 발주 방식. 밝은 바탕에서 색각 이상 구분을 검사한 값이다.


def sim_file():
    """가장 최근 결과. 실제 에이전트로 돌린 것이 있으면 그것을, 없으면 모델 없이 돌린 것을 고른다."""
    files = sorted(SIM_DIR.glob("sim-*.json"))
    real = [f for f in files if not f.name.startswith("sim-dry-")]
    return (real or files or [None])[-1]


def stock_chart(name, unit, safety, series):
    """품목 하나의 재고 선. series는 발주 방식 순서대로의 일별 재고."""
    width, height, left, top = 300, 120, 34, 8
    days, top_value = len(series[0]), max(max(max(line) for line in series), safety) or 1
    x = lambda d: left + d * (width - left - 4) / max(days - 1, 1)
    y = lambda v: top + (height - top - 16) * (1 - v / top_value)
    lines = "".join(f'<polyline fill="none" stroke="{color}" stroke-width="2" stroke-linejoin="round" points="{" ".join(f"{x(d):.1f},{y(v):.1f}" for d, v in enumerate(line))}"/>'
                    for color, line in zip(SIM_COLORS, series))
    hover = "".join(f'<rect x="{x(d - .5):.1f}" y="{top}" width="{x(1) - x(0):.1f}" height="{height - top - 16}"><title>{d + 1}일차: '
                    + ", ".join(f"{arm} {line[d]:,}" for arm, line in zip(SIM_ARMS, series)) + f" {escape(unit)}</title></rect>" for d in range(days))
    return (f'<figure><figcaption>{escape(name)}</figcaption><svg viewBox="0 0 {width} {height}" role="img" aria-label="{escape(name)} 일별 재고">'
            f'<line x1="{left}" x2="{width - 4}" y1="{y(0):.1f}" y2="{y(0):.1f}" stroke="#c8c6c4"/>'
            f'<line x1="{left}" x2="{width - 4}" y1="{y(safety):.1f}" y2="{y(safety):.1f}" stroke="#252423" stroke-dasharray="3 3" opacity=".6"/>'
            f'<text x="{left - 4}" y="{y(safety) + 3:.1f}" text-anchor="end">{safety:,}</text><text x="{left - 4}" y="{y(0) + 3:.1f}" text-anchor="end">0</text>'
            f'<text x="{left}" y="{height - 2}">1일</text><text x="{width - 4}" y="{height - 2}" text-anchor="end">{days}일</text>{lines}{hover}</svg></figure>')


SIM_ARMS = ("에이전트", "가장 싼 곳")


SIM_TILES = [("exception_invoices", "예외 송장", "건", 1, True), ("purchase_cost", "구매 금액", "원", 0, True),
             ("avg_days_to_approve", "승인까지 평균 일수", "일", 1, False), ("stockout_days", "재고가 바닥난 품목·일", "", 1, False)]


def sim_bar(value, longest, color, text):
    return f'<span><i style="width:{value / (longest or 1) * 62:.1f}%;background:{color}"></i>{text}</span>'


SIM_TRUTH = {"price": "단가를 5% 높게 청구", "over": "덜 납품하고 발주 수량대로 청구", "dup": "같은 청구를 한 번 더 보냄", None: "오류 없음"}
SIM_PICK = {"exception_invoices": ("에이전트가 조사한 송장", lambda e: e["by"] == "agent"),
            "wrong_decisions": ("정답과 다르게 결정했거나 담당자에게 넘어간 송장", lambda e: not e["correct"] or e["human"]),
            "avg_days_to_approve": ("첫 송장이 온 날보다 늦게 승인된 송장", lambda e: (e["wait"] or 0) > 0)}


def sim_detail(key, label, data, scenario, mine):
    """숫자 타일을 눌렀을 때: 회차별 값과, 그 숫자를 이루는 발주·송장 한 건씩."""
    supplier = {row[0]: row[1] for row in sim_data.SUPPLIERS}
    item = {row[0]: row[2] for row in sim_data.ITEMS}
    arm_key = {arm: f'<span class="key a{i}"></span>{arm}' for i, arm in enumerate(SIM_ARMS)}
    repeats = sorted({r["repeat"] for arm in SIM_ARMS for r in mine[scenario, arm]})
    value = lambda arm, n: next((r["metrics"].get(key) for r in mine[scenario, arm] if r["repeat"] == n), None)
    show = lambda v: "-" if v is None else f"{v:,}"
    out = (f'<h3>회차별 값</h3><table><tr><th>회차</th>' + "".join(f'<th class="n">{arm}</th>' for arm in SIM_ARMS) + "</tr>"
           + "".join(f"<tr><td>{n}회차</td>" + "".join(f'<td class="n">{show(value(arm, n))}</td>' for arm in SIM_ARMS) + "</tr>" for n in repeats) + "</table>")
    rows = [(arm, r["repeat"], e) for arm in SIM_ARMS for r in mine[scenario, arm] for e in r.get("events", [])]
    if key == "stockout_days":   # 저장된 일별 재고에서 바로 읽는다
        hits = [(arm, r["repeat"], item.get(i, i), day + 1) for arm in SIM_ARMS for r in mine[scenario, arm] for i, line in r["stock"].items() for day, v in enumerate(line) if v == 0]
        return out + "<h3>재고가 0이 된 날</h3>" + ("<table><tr><th>방식</th><th>회차</th><th>품목</th><th>날</th></tr>"
                + "".join(f"<tr><td>{arm_key[arm]}</td><td>{n}회차</td><td>{escape(i)}</td><td>{day}일차</td></tr>" for arm, n, i, day in hits) + "</table>"
                if hits else '<p class="empty">없습니다.</p>')
    if not rows:
        return out + '<p class="empty">이 결과 파일에는 발주와 송장 한 건씩의 기록이 없습니다.</p>'
    if key == "purchase_cost":
        total = {}
        for arm, _, e in rows:
            if e["type"] == "order":
                count, amount = total.get((e["item"], e["supplier"], e["unit_price"], arm), (0, 0))
                total[e["item"], e["supplier"], e["unit_price"], arm] = (count + 1, amount + e["qty"] * e["unit_price"])
        out += (f'<h3>품목과 공급사별 발주 ({len(repeats)}회 합계)</h3><table><tr><th>품목</th><th>방식</th><th>공급사</th><th class="n">단가</th><th class="n">발주</th><th class="n">금액</th></tr>'
                + "".join(f'<tr><td>{escape(item.get(i, i))}</td><td>{arm_key[arm]}</td><td>{escape(supplier.get(sup, sup))}</td><td class="n">{won(price)}</td><td class="n">{count}건</td><td class="n">{won(amount)}</td></tr>'
                          for (i, sup, price, arm), (count, amount) in sorted(total.items(), key=lambda pair: (pair[0][0], SIM_ARMS.index(pair[0][3])))) + "</table>")
        orders = [(n, e) for arm, n, e in rows if e["type"] == "order" and arm == SIM_ARMS[0]]
        warned = sum(bool(e["warning"]) for _, e in orders)
        return out + (f"<details><summary>에이전트 방식의 발주 한 건씩 ({len(orders)}건, 경고 {warned}건)</summary><table><tr><th>회차</th><th>날짜</th><th>품목</th><th>공급사</th><th>결정</th><th>근거와 경고</th></tr>"
                      + "".join(f'<tr><td>{n}회차</td><td>{e["day"]}</td><td>{escape(item.get(e["item"], e["item"]))}</td><td>{escape(supplier.get(e["supplier"], e["supplier"]))}</td><td>{WHO[e["by"]]}</td>'
                                f'<td class="reason wrap">{sentences(e["reason"])}{"<br><b>경고:</b> " + escape(e["warning"]) if e["warning"] else ""}</td></tr>' for n, e in orders) + "</table></details>")
    title, keep = SIM_PICK[key]
    picked = [(arm, n, e) for arm, n, e in rows if e["type"] == "invoice" and keep(e)]
    out += f"<h3>{title} ({len(picked)}건)</h3>"
    if not picked:
        return out + '<p class="empty">없습니다.</p>'
    out += "<table><tr><th>방식</th><th>회차</th><th>날짜</th><th>공급사</th><th>품목</th><th>심어 둔 오류</th><th>결정</th></tr>"
    for arm, n, e in picked:
        who = WHO[e["by"]] + (" → 담당자" if e["human"] else "") + ("" if e["correct"] else " · 정답과 다름") + (f' · {e["wait"]}일 뒤 승인' if e["wait"] else "")
        text = sentences(e["reason"]) + (f'<br><b>공급사 문의 초안:</b> {escape(e["message"])}' if e["message"] else "")
        out += (f'<tr><td>{arm_key[arm]}</td><td>{n}회차</td><td>{e["day"]}</td><td>{escape(supplier.get(e["supplier"], e["supplier"]))}</td><td>{escape(item.get(e["item"], e["item"]))}</td>'
                f'<td>{SIM_TRUTH[e["truth"]]}</td><td>{tag(e["decision"])} <small>{who}</small></td></tr>'
                f'<tr class="more"><td class="wrap" colspan="7"><details><summary>근거 보기</summary><div class="reason">{text}</div></details></td></tr>')
    return out + "</table>"


REVIEW_DIR = Path(__file__).resolve().parent / "eval_results"


def compare_table(findings):
    """규칙이 남긴 불일치 문장(rules.check)을 청구와 기준을 나란히 놓은 표로 바꾼다. 모르는 모양의 문장은 그대로 한 줄에 쓴다."""
    rows = {}
    for text in findings:
        pair = re.fullmatch(r"\S+ (\S+): 청구 (단가|수량) (\d+)원?, (?:발주일 기준 )?(발주|계약|입고) (?:단가|수량|합계) (\d+)원? \(차이 ([\d.]+)%\)", text)
        if pair:
            part, kind, billed, base, value, diff = pair.groups()
            rows.setdefault((part, kind, int(billed), int(value), diff), []).append(base)   # 발주와 계약의 값이 같으면 한 줄로 합친다
        else:
            rows[text] = None
    body = ""
    for key, bases in rows.items():
        if bases:
            part, kind, billed, value, diff = key
            unit = "원" if kind == "단가" else ""
            body += (f'<tr><td>{escape(part)}</td><td>{kind}</td><td class="n">{billed:,}{unit}</td><td class="n">{value:,}{unit} <span class="sub">{"·".join(bases)}</span></td>'
                     f'<td class="n"><span class="tag escalate">{diff}% 다름</span></td></tr>')
        elif twice := re.fullmatch(r"\S+ (\S+): 같은 발주 품목을 청구한 다른 송장이 있음 \(다른 송장의 청구 수량 합계 (\d+)\)", key):
            body += f'<tr><td>{escape(twice[1])}</td><td>중복 청구</td><td class="n" colspan="3"><span class="tag escalate">다른 송장이 이미 {int(twice[2]):,} 청구</span></td></tr>'
        else:
            body += f'<tr><td colspan="5">{escape(key)}</td></tr>'
    return f'<table class="compare"><tr><th>품목</th><th>비교</th><th class="n">송장 청구</th><th class="n">기준</th><th class="n">차이</th></tr>{body}</table>'


def page_reviews():
    """저장된 검토 에이전트 평가(evaluate_review.py). 가장 최근의 3회 반복 결과를 보여 준다. 모델을 부르지 않는다."""
    saved = [(path, json.loads(path.read_text(encoding="utf-8"))) for path in sorted(REVIEW_DIR.glob("review-*.json"))]
    saved = [(path, data) for path, data in saved if "rounds" in data]  # 첫 평가(1회)는 모양이 달라 뺀다
    if not saved:
        return layout("검토 에이전트 평가", '<h1>검토 에이전트 평가</h1><p class="empty">저장된 결과가 없습니다. <code>.venv/bin/python evaluate_review.py</code>로 만듭니다(과금).</p>')
    path, data = saved[-1]
    items = data["items"]
    name = lambda group: escape(re.sub(r"^(심음 )?[가나다]: ", "만든 것: ", group))  # noqa: E731  묶음의 가나다는 기록용 이름이다
    blocked = lambda item: [each["verdict"] == "escalate" for each in item["reviews"]]  # noqa: E731
    rows = ""
    for group in dict.fromkeys(item["group"] for item in items):
        mine = [item for item in items if item["group"] == group]
        rows += (f'<tr><td>{name(group)}</td><td class="n">{len(mine)}</td><td class="n">{sum(item["price_code"] for item in mine)}</td><td class="n">{sum(item["wide_code"] for item in mine)}</td>'
                 f'<td class="n">{" / ".join(str(sum(each)) for each in zip(*map(blocked, mine)))}</td></tr>')

    def one(item):
        """사례 하나: 값 비교표와 두 에이전트의 결정만 보이고, 글은 원문 보기에 넣는다."""
        who = "조사 에이전트" if item["group"] in ("실제 잘못 승인", "올바른 승인") else "만들어 넣은 결정"
        looked = "".join(f"<pre>{escape(call['tool'])}({escape(json.dumps(call['input'], ensure_ascii=False))})\n→ {escape(str(call['result']))}</pre>" for call in item.get("tool_calls", []))
        verdict = "escalate" if blocked(item)[0] else "approve"
        return (f'<p class="sub">{escape(item["type"])} · {escape(item["id"])}</p>{compare_table(item["findings"])}'
                f'<p>{who} {tag("approve")} → 검토 에이전트 {tag("escalate" if blocked(item)[0] else "approve")} <span class="sub">3회 중 {sum(blocked(item))}회 넘김</span></p>'
                f'<details><summary>원문 보기</summary><div class="dash"><div class="pane ok"><b>{who}의 근거</b> {tag("approve")}<p>{sentences(item["reason"])}</p></div>'
                f'<div class="pane {"stop" if verdict == "escalate" else "ok"}"><b>검토 에이전트의 판단</b> {tag(verdict)} <span class="sub">1회차</span><p>{sentences(item["reviews"][0]["reason"])}</p></div></div>'
                + (f'<details><summary>조회한 자료 {len(item.get("tool_calls", []))}건</summary>{looked}</details>' if looked else "") + "</details>")

    def samples(group):
        """묶음마다 첫 사례만 보이고 나머지는 접는다."""
        first, *rest = [item for item in items if item["group"] == group]
        more = "".join(f'<details><summary>{escape(item["type"])} · {escape(item["id"])}</summary>{one(item)}</details>' for item in rest)
        return f'<section class="box"><h3>{name(group)}</h3>{one(first)}' + (f'<details><summary>나머지 {len(rest)}건 더 보기</summary><div class="rest">{more}</div></details>' if rest else "") + "</section>"

    wrong = [item for item in items if item["group"] != "올바른 승인"]
    groups = sorted(dict.fromkeys(item["group"] for item in wrong), key=lambda group: group != "실제 잘못 승인")
    stopped = [item for item in items if item["group"] == "올바른 승인" and any(blocked(item))]
    return layout("검토 에이전트 평가", (
        '<h1>검토 에이전트 평가</h1>'
        '<h2>담당자에게 넘긴 건수</h2><table><tr><th>묶음</th><th class="n">건수</th><th class="n">코드: 단가만</th><th class="n">코드: 수량·중복까지</th><th class="n">검토 에이전트(회차별)</th></tr>'
        f'{rows}</table>'
        f'<details><summary>판정 기준과 결과</summary><p class="sub">{escape(path.name)} · {escape(data["model"])} · {data["rounds"]}회</p><pre>{escape(chr(10).join(data["summary"]))}</pre></details>'
        + (f'<h2>잘못 막은 승인 {len(stopped)}건</h2>{"".join(map(one, stopped))}' if stopped else "")
        + f'<h2>틀린 승인 {len(wrong)}건 <small class="sub">묶음마다 한 건씩</small></h2>{"".join(map(samples, groups))}'))


def page_simulation(chosen=0, detail=None):
    path = sim_file()
    if path is None:
        return layout("시뮬레이션", '<h1>시뮬레이션</h1><p class="empty">저장된 결과가 없습니다. <code>.venv/bin/python simulate.py --dry</code>로 만들 수 있습니다.</p>')
    data = json.loads(path.read_text(encoding="utf-8"))
    runs, total = data["runs"], len(data["scenarios"]) * len(SIM_ARMS) * data["repeats"]
    # 평소(실제 에이전트, 다 끝난 결과)에는 아무것도 적지 않고, 모델 없이 돌렸거나 덜 끝난 결과일 때만 알린다
    caveat = " · ".join(filter(None, ["모델 없이 돌린 값" if data["dry"] else "", f"실행 {len(runs)}/{total}" if len(runs) < total else ""]))
    name = {supplier[0]: supplier[1] for supplier in sim_data.SUPPLIERS}
    legend = "".join(f'<span class="key a{i}"></span>{arm}' for i, arm in enumerate(SIM_ARMS))
    mine = {(scenario, arm): sorted((r for r in runs if (r["scenario"], r["arm"]) == (scenario, arm)), key=lambda r: r["repeat"])
            for scenario in data["scenarios"] for arm in SIM_ARMS}
    names = list(data["scenarios"])
    done = [scenario for scenario in names if all(mine[scenario, arm] for arm in SIM_ARMS)]   # 두 방식이 모두 있는 조건만 비교한다

    def cell(scenario, arm, key):
        values = [r["metrics"][key] for r in mine[scenario, arm] if r["metrics"].get(key) is not None]
        return (mean(values), pstdev(values)) if values else None

    body = (f'<h1>시뮬레이션</h1>'
            + (f'<p class="sub">{caveat}</p>' if caveat else ""))
    if not done:
        return layout("시뮬레이션", body + '<p class="empty">두 방식이 모두 끝난 조건이 아직 없습니다.</p>')
    scenario = names[chosen] if 0 <= chosen < len(names) and names[chosen] in done else done[0]
    rates = data["scenarios"][scenario]
    body += ('<p class="tabs" role="navigation" aria-label="조건">'
             + "".join(f'<a href="/simulation?c={i}"{" aria-current=page" if each == scenario else ""}>{escape(each)}</a>' if each in done
                       else f"<span>{escape(each)} (결과 없음)</span>" for i, each in enumerate(names)) + "</p>")

    # 숫자 타일: 가장 싼 곳과 비교한 에이전트 방식의 차이. 차이가 표준편차보다 작으면 차이로 적지 않는다.
    tiles, link = "", lambda key: f'/simulation?c={names.index(scenario)}&amp;d={key}#detail'
    for key, label, unit, digits, percent in SIM_TILES:
        ours, theirs = (cell(scenario, arm, key) for arm in SIM_ARMS)
        if not (ours and theirs):
            continue
        gap = ours[0] - theirs[0]
        if gap == 0:
            head = "같음"
        elif abs(gap) <= max(ours[1], theirs[1]):
            head = "차이 없음"
        else:
            head = f"{gap / theirs[0] * 100:+.{0 if abs(gap / theirs[0]) >= .1 else 2}f}%" if percent and theirs[0] else f"{gap:+,.{digits}f}{unit}"
        note = " (편차 안)" if head == "차이 없음" else ""
        tiles += (f'<a class="card{" on" if key == detail else ""}" href="{link(key)}"><b>{head}</b>{label}{note}<br><small><span class="pair"><span class="key a0"></span>{ours[0]:,.{digits}f}{unit}</span> '
                  f'<span class="pair"><span class="key a1"></span>{theirs[0]:,.{digits}f}{unit}</span></small></a>')
    here = [r for arm in SIM_ARMS for r in mine[scenario, arm]]
    calls = sum(r["metrics"]["sourcing_calls"] + r["metrics"]["invoice_calls"] for r in here)
    tiles += (f'<a class="card{" on" if detail == "wrong_decisions" else ""}" href="{link("wrong_decisions")}"><b>{sum(r["metrics"]["wrong_decisions"] for r in here)}</b>틀린 송장 결정<br>'
              f"<small>에이전트 호출 {calls:,}회 중</small></a>")
    body += f'<div class="cards wide">{tiles}</div><p class="legend">{legend} · 큰 글씨는 가장 싼 곳 대비 에이전트 방식의 차이, {data["repeats"]}회 평균</p>'

    labels = {**{key: label for key, label, *_ in SIM_TILES}, "wrong_decisions": "틀린 송장 결정"}
    if detail in labels:
        body += (f'<section id="detail" class="box"><h2>{labels[detail]} 자세히 <small>{escape(scenario)} · <a href="/simulation?c={names.index(scenario)}">닫기</a></small></h2>'
                 f"{sim_detail(detail, labels[detail], data, scenario, mine)}</section>")
    # 왼쪽: 조건 셋의 예외 송장, 고른 조건의 발주처. 오른쪽: 고른 조건의 품목별 재고.
    cells = {(each, arm): cell(each, arm, "exception_invoices") for each in done for arm in SIM_ARMS}
    longest = max((c[0] for c in cells.values() if c), default=0)
    rows = ""
    for each in done:
        rows += f'<div class="grp{" on" if each == scenario else ""}">{escape(each)}</div>'
        for arm, color in zip(SIM_ARMS, SIM_COLORS):
            c = cells[each, arm]
            rows += f"<span>{arm}</span>" + (sim_bar(c[0], longest, color, f"{c[0]:.1f}건 <small>± {c[1]:.1f}</small>") if c else "<span>-</span>")
    picked = {arm: {} for arm in SIM_ARMS}
    for arm in SIM_ARMS:
        for r in mine[scenario, arm]:
            for supplier, n in r["picked"].items():
                picked[arm][supplier] = picked[arm].get(supplier, 0) + n
    most = max((n for arm in SIM_ARMS for n in picked[arm].values()), default=1)
    table = "<table><tr><th>공급사</th><th>가정한 오류율</th>" + "".join(f"<th>{arm}</th>" for arm in SIM_ARMS) + "</tr>"
    for supplier, rate in sorted(rates.items(), key=lambda pair: -pair[1]):
        table += (f'<tr><td>{escape(name.get(supplier, supplier))}</td><td class="cmpcell">{sim_bar(rate, max(rates.values()), "#8a8a8a", f"{rate:.0%}")}</td>'
                  + "".join(f'<td class="cmpcell">{sim_bar(picked[arm].get(supplier, 0), most, color, f"{picked[arm].get(supplier, 0)}건")}</td>' for arm, color in zip(SIM_ARMS, SIM_COLORS)) + "</tr>")
    left = (f'<figure><figcaption>예외 송장, 조건 셋 비교</figcaption><div class="cmp">{rows}</div></figure>'
            f'<figure><figcaption>어느 공급사에 발주했나</figcaption>{table}</table></figure>')
    # 평균을 내면 톱니 모양과 재고 바닥이 뭉개지므로, 두 방식에 같은 회차 하나를 그린다.
    both = sorted({r["repeat"] for r in mine[scenario, SIM_ARMS[0]]} & {r["repeat"] for r in mine[scenario, SIM_ARMS[1]]})
    right = ""
    if both:
        pair = [next(r for r in mine[scenario, arm] if r["repeat"] == both[0])["stock"] for arm in SIM_ARMS]
        right = (f'<figure><figcaption>일별 재고</figcaption><div class="charts">'
                 + "".join(stock_chart(item[2], item[3], data["plan"][item[0]][2], [line[item[0]] for line in pair]) for item in sim_data.ITEMS if item[0] in pair[0])
                 + "</div></figure>")
    body += f'<div class="dash"><div>{left}</div><div>{right}</div></div>'
    body += f"<details><summary>모든 지표 표 ({escape(scenario)})</summary><table><tr><th>지표 (평균 ± 표준편차)</th>" + "".join(f'<th class="n">{arm}</th>' for arm in SIM_ARMS) + "</tr>"
    for key, label in SIM_ROWS:
        shown = [cell(scenario, arm, key) for arm in SIM_ARMS]
        body += f"<tr><td>{label}</td>" + "".join(f'<td class="n">{(f"{c[0]:,.0f} ± {c[1]:,.0f}" if c[0] >= 1000 else f"{c[0]:,.1f} ± {c[1]:,.1f}") if c else "-"}</td>' for c in shown) + "</tr>"
    return layout("시뮬레이션", body + "</table></details>")

PAGES = {"invoice": page_invoice, "request": page_request, "order": page_order}


# 서버 ----------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    settings = None
    client = None  # main()이 제한 시간을 건 모델 클라이언트를 넣는다. 점검에서는 가짜를 넣는다
    busy = threading.Lock()  # 처리 요청은 한 번에 하나만: 버튼을 두 번 눌러도 같은 송장을 두 번 처리하지 않는다

    def send(self, html, status=200):
        data = html.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path, _, query = self.path.partition("?")
        message = parse_qs(query).get("m", [""])[0]  # 양식을 처리한 뒤 돌아올 때 붙는 안내문
        try:
            found = re.fullmatch(r"/(invoice|request|order)/([\w-]+)", path)
            if path == "/":
                self.send(page_dashboard())
            elif path == "/work":
                self.send(page_work(message))
            elif path == "/reviews":
                self.send(page_reviews())
            elif sim := re.fullmatch(r"/simulation(\?c=(\d)(&d=(\w+))?)?", self.path):
                self.send(page_simulation(int(sim.group(2) or 0), sim.group(4)))
            elif found:
                self.send(PAGES[found.group(1)](found.group(2), message))
            else:
                self.send(layout("없는 주소", '<p>없는 주소입니다. <a href="/">대시보드로</a></p>'), 404)
        except ValueError as error:
            # 돌아갈 화면의 번호가 틀렸으면 첫 화면에 안내문만 보여 준다
            self.send(page_work(message) if message else layout("오류", f'<p>{escape(said(error))} <a href="/">대시보드로</a></p>'), 200 if message else 404)
        except ConnectionError:  # 응답을 기다리지 않고 화면을 닫았다
            pass
        except Exception as error:  # noqa: BLE001  응답 없이 연결이 끊기지 않게, 무슨 오류인지 화면에 보여 준다
            self.send(layout("오류", f'<p>화면을 만들지 못했습니다: {escape(type(error).__name__)}: {escape(str(error))} <a href="/">대시보드로</a></p>'), 500)

    def do_POST(self):
        # shortcut: 로그인과 CSRF 방어가 없다. 127.0.0.1에서 혼자 쓰는 시연용이라서다. 여러 사람이 쓰게 되면 둘 다 넣어야 한다.
        back = None
        try:
            size = int(self.headers.get("Content-Length") or 0)
            form = {key: values[0] for key, values in parse_qs(self.rfile.read(size).decode()).items()}
            invoice_id = form.get("invoice_id", "")
            # 처리한 뒤 보여 줄 화면: 양식을 보낸 화면으로 돌아간다
            back = next(((kind, form[key]) for kind, key in (("invoice", "invoice_id"), ("request", "request_id"), ("order", "po_id")) if form.get(key)), None)
            with self.busy:
                message = self.act(form, invoice_id)
            if message is None:
                return self.send(layout("없는 주소", "<p>없는 주소입니다.</p>"), 404)
            if isinstance(message, tuple):  # 새로 만든 송장처럼 다른 화면으로 갈 때
                message, back = message
        except ValueError as error:
            message = f"처리하지 못했습니다: {said(error)}"
        except Exception as error:  # noqa: BLE001  모델 호출 오류(키, 한도, 연결)를 화면에 보여 준다
            message = f"에이전트 호출에 실패했습니다: {type(error).__name__}: {error}"
        # 화면을 바로 그리지 않고 그 화면으로 보낸다: 새로 고침을 눌러도 입고 등록 같은 양식이 다시 보내지지 않는다
        where = f"/{back[0]}/{quote(str(back[1]))}" if back and self.path not in ("/check-stock", "/process-all", "/source-all") else "/work"
        try:
            self.send_response(303)
            self.send_header("Location", f"{where}?m={quote(message[:300])}")
            self.send_header("Content-Length", "0")
            self.end_headers()
        except ConnectionError:  # 기다리다 화면을 닫았다. 처리 결과는 이미 저장됐다
            pass

    def act(self, form, invoice_id):
        """요청을 실행하고 화면에 보여 줄 안내문을 돌려준다. 없는 주소면 None."""
        if self.path == "/review":
            review(invoice_id, form.get("action"), form.get("note", ""))
            return "담당자 결정을 기록했습니다."
        if self.path == "/receipt":
            if not form.get("po_line_id", "").isdigit():
                raise ValueError("입고할 품목이 없습니다")
            if not form.get("qty", "").isdigit():
                raise ValueError("입고 수량은 숫자로 적어야 합니다")
            return "입고를 등록했습니다. " + reprocessed(*add_receipt(int(form["po_line_id"]), form.get("received_date", ""), int(form["qty"]), self.settings, self.client))
        if self.path == "/close-order":
            return "발주서를 닫았습니다. " + reprocessed(*close_order(form.get("po_id", ""), self.settings, self.client))
        if self.path == "/process":
            # shortcut: 에이전트 호출이 끝날 때까지 화면이 기다린다(건당 10~20초). 건수가 많아지면 백그라운드 작업으로 바꾼다.
            process(invoice_id, self.settings, self.client)
            return "송장을 처리했습니다."
        if self.path == "/source":
            if not form.get("request_id", "").isdigit():
                raise ValueError("구매 요청 번호가 없습니다")
            result = source(int(form["request_id"]), self.client)
            return "발주 에이전트가 발주했습니다." if result["decision"] == "order" else "발주 에이전트가 구매 담당자에게 넘겼습니다."
        if self.path == "/source-all":
            todo = [row["id"] for row in tools._rows("SELECT id FROM purchase_requests WHERE status = 'open' ORDER BY id")]
            results, failed = each_one(todo, lambda each: source(each, self.client)["decision"])
            return f"구매 요청 {len(results)}건을 처리했습니다. 발주 {results.count('order')}건, 담당자에게 넘김 {results.count('escalate')}건." + failed
        if self.path == "/request-review":
            if not form.get("request_id", "").isdigit():
                raise ValueError("구매 요청 번호가 없습니다")
            sourcing.review(int(form["request_id"]), form.get("action"), form.get("supplier_id", ""), form.get("note", ""), date.today().isoformat())
            return "구매 담당자 결정을 기록했습니다."
        if self.path == "/register":
            new = register(form.get("po_id", ""), form.get("invoice_no", ""), form.get("invoice_date", ""), form)
            return f"송장 {new}을(를) 등록했습니다. 아래 버튼으로 처리하세요.", ("invoice", new)
        if self.path == "/check-stock":
            made = purchasing.create_requests(date.today(), purchasing.load_settings())
            return f"구매 요청 {len(made)}건을 만들었습니다." if made else "모자란 품목이 없습니다."
        if self.path == "/pay":
            paid = purchasing.pay_due(day(form.get("as_of", "")))
            return f"송장 {len(paid)}건을 지급 처리했습니다." if paid else "기준일까지 지급 예정인 송장이 없습니다."
        if self.path == "/process-all":
            todo = [row["id"] for row in invoices() if row["state"] is None]
            done, failed = each_one(todo, lambda each: process(each, self.settings, self.client))
            return f"송장 {len(done)}건을 처리했습니다." + failed
        return None

    def log_message(self, *args):  # 요청마다 찍히는 기본 로그를 끈다
        pass


def main():
    if not tools.DB_PATH.exists():
        sys.exit("p2p.db가 없습니다. 먼저 .venv/bin/python seed.py를 실행하세요.")
    Handler.settings = rules.load_settings()
    # 스레드 서버: 브라우저가 미리 열어 둔 빈 연결이 다른 요청을 막지 않게 한다. 127.0.0.1이라 이 컴퓨터에서만 열린다.
    # 기본 제한 시간은 10분이라 응답이 멈추면 화면도 그만큼 멈춘다. 한 번에 60초까지만 기다리고 세 번까지 다시 시도한다.
    Handler.client = anthropic.Anthropic(timeout=anthropic.Timeout(60, connect=5), max_retries=3)
    try:
        server = ThreadingHTTPServer(("127.0.0.1", 8000), Handler)
    except OSError:
        sys.exit("8000번 포트를 이미 쓰고 있습니다. 먼저 띄운 app.py가 있으면 그 창에서 Ctrl+C로 끝내세요.")
    print("http://127.0.0.1:8000 에서 열립니다. 끝내려면 Ctrl+C.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
