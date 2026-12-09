"""현황 화면. 실행(이 폴더에서): .venv/bin/python app.py  →  http://127.0.0.1:8000

송장이 들어와 끝까지 처리되는 과정을 보여 준다.
  - 담당자 처리함: 에이전트나 규칙이 넘긴 건을 담당자가 승인하거나 반려한다.
  - 보류 건 재처리: 입고를 등록하면 그 발주서를 기다리던 보류 송장을 다시 검사한다.
  - 공급사별 예외 현황, 재고와 구매 요청, 지급 예정.
먼저 .venv/bin/python seed.py 로 p2p.db를 만들고, run.py --dev 로 송장을 처리해 두면 볼 것이 생긴다.
"""
import json
import re
import sqlite3
import sys
import threading
from contextlib import closing
from datetime import date
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import agent
import purchasing
import rules
import run
import tools

LABEL = {"approve": "승인", "hold": "보류", "ask_supplier": "공급사 문의", "escalate": "담당자 대기", "reject": "반려",
         None: "미처리", "paid": "과거 지급"}
WHO = {"rule": "규칙", "agent": "에이전트", "human": "담당자"}
REQUEST = {"open": "발주 대기", "ordered": "발주함", "escalated": "담당자 대기", "cancelled": "취소"}


def invoices():
    """송장마다 최신 결정을 붙인다. state는 최신 결정값, 결정이 없으면 None(미처리) 또는 'paid'(이미 지급된 과거 송장)."""
    rows = tools._rows(
        """SELECT i.id, i.invoice_no, i.invoice_date, i.total_amount, i.status, i.supplier_id, s.name AS supplier_name,
                  d.decision, d.decided_by, d.reason
           FROM invoices i JOIN suppliers s ON s.id = i.supplier_id
           LEFT JOIN decisions d ON d.id = (SELECT MAX(id) FROM decisions WHERE invoice_id = i.id)
           ORDER BY i.invoice_date, i.id"""
    )
    for row in rows:
        row["state"] = row["decision"] or ("paid" if row["status"] == "paid" else None)
    return rows


def state_of(invoice_id):
    found = [row for row in invoices() if row["id"] == invoice_id]
    if not found:
        raise ValueError(f"송장 {invoice_id}가 없습니다")
    return found[0]["state"]


def review(invoice_id, action, note):
    """담당자가 넘어온 건을 승인하거나 반려한다."""
    if action not in ("approve", "reject"):
        raise ValueError("승인 또는 반려만 고를 수 있습니다")
    if not note.strip():
        raise ValueError("사유를 적어야 합니다")
    if state_of(invoice_id) != "escalate":
        raise ValueError(f"송장 {invoice_id}는 담당자 대기 상태가 아닙니다")
    agent.record(invoice_id, {"decision": action, "reason": note.strip(), "supplier_message": "", "tool_calls": []}, "human")
    if action == "reject":  # 규칙이 반려된 송장의 청구를 중복으로 세지 않게 상태를 남긴다
        with closing(sqlite3.connect(tools.DB_PATH)) as db, db:
            db.execute("UPDATE invoices SET status = 'rejected' WHERE id = ?", (invoice_id,))


def add_receipt(po_line_id, received_date, qty, settings, client=None):
    """입고를 등록하고, 그 발주서를 기다리던 보류 송장을 다시 처리한다. 다시 처리한 송장 번호를 돌려준다."""
    date.fromisoformat(received_date)  # 날짜 형식이 틀리면 ValueError
    if qty <= 0:
        raise ValueError("입고 수량은 1 이상이어야 합니다")
    line = tools._rows("SELECT pl.po_id, po.status FROM po_lines pl JOIN purchase_orders po ON po.id = pl.po_id WHERE pl.id = ?", po_line_id)
    if not line:
        raise ValueError("없는 발주 품목입니다")
    if line[0]["status"] != "open":
        raise ValueError(f"발주서 {line[0]['po_id']}는 {line[0]['status']} 상태라 입고를 등록할 수 없습니다")
    purchasing.receive(po_line_id, received_date, qty)
    waiting = tools._rows(
        """SELECT DISTINCT il.invoice_id FROM invoice_lines il JOIN po_lines pl ON pl.id = il.po_line_id
           WHERE pl.po_id = ? ORDER BY il.invoice_id""", line[0]["po_id"])
    again = [row["invoice_id"] for row in waiting if state_of(row["invoice_id"]) == "hold"]
    for invoice_id in again:
        run.process(invoice_id, settings, client)
    return again


def process(invoice_id, settings, client=None):
    if state_of(invoice_id) is not None:
        raise ValueError(f"송장 {invoice_id}는 이미 처리됐습니다")
    run.process(invoice_id, settings, client)


# 화면 ----------------------------------------------------------------------

STYLE = """
body{font-family:system-ui,"Malgun Gothic",sans-serif;margin:0;background:#f6f6f4;color:#1c1c1c;line-height:1.5}
main{max-width:1080px;margin:0 auto;padding:20px 20px 60px}
h1{font-size:1.35rem;margin:0 0 4px} h2{font-size:1.05rem;margin:28px 0 8px}
a{color:#0b57a4} .sub{color:#555;font-size:.9rem}
table{width:100%;border-collapse:collapse;background:#fff;font-size:.9rem}
th,td{border-bottom:1px solid #ddd;padding:7px 9px;text-align:left;vertical-align:top}
th{background:#ececea;font-weight:600} table.inv th,table.inv td:not(:last-child){white-space:nowrap} td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
.tag{display:inline-block;padding:1px 8px;border-radius:3px;font-size:.82rem;font-weight:600;border:1px solid}
.approve{color:#17603a;background:#e6f3ea}.hold{color:#7a5200;background:#fbf0d5}.ask_supplier{color:#1d4f91;background:#e5eefb}
.escalate{color:#8f1d1d;background:#fbe6e6}.reject{color:#3b3b3b;background:#e4e4e4}.None{color:#555;background:#fff}.paid{color:#555;background:#f0f0f0}
.cards{display:flex;gap:10px;flex-wrap:wrap;margin:14px 0}
.card{background:#fff;border:1px solid #ddd;padding:10px 16px;min-width:108px}
.card b{display:block;font-size:1.5rem}
.box{background:#fff;border:1px solid #ddd;padding:12px 16px;margin:10px 0}
.reason{white-space:pre-wrap} pre{white-space:pre-wrap;word-break:break-all;font-size:.8rem;background:#f3f3f1;padding:8px;margin:6px 0}
form.inline{display:inline} label{display:block;margin:6px 0 2px;font-size:.88rem;font-weight:600}
input,textarea,button{font:inherit;padding:5px 8px} textarea{width:100%;box-sizing:border-box}
button{cursor:pointer;border:1px solid #555;background:#fff;border-radius:3px} button.go{background:#17603a;color:#fff;border-color:#17603a}
button.no{background:#8f1d1d;color:#fff;border-color:#8f1d1d}
.msg{background:#fff7d6;border:1px solid #d9b100;padding:8px 12px;margin:10px 0}
.empty{color:#666;padding:8px 0}
"""


def tag(state):
    return f'<span class="tag {state}">{LABEL[state]}</span>'


def won(amount):
    return f"{amount:,}원"


def layout(title, body, message=""):
    note = f'<p class="msg" role="status">{escape(message)}</p>' if message else ""
    return (f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{escape(title)}</title><style>{STYLE}</style></head><body><main>{note}{body}</main></body></html>")


def invoice_table(rows, empty):
    if not rows:
        return f'<p class="empty">{empty}</p>'
    body = "".join(
        f'<tr><td><a href="/invoice/{escape(row["id"])}">{escape(row["id"])}</a></td><td>{escape(row["supplier_name"])}</td>'
        f'<td>{escape(row["invoice_date"])}</td><td class="n">{won(row["total_amount"])}</td><td>{tag(row["state"])}</td>'
        f'<td>{WHO.get(row["decided_by"], "")}</td><td>{escape((row["reason"] or "")[:90])}{"…" if len(row["reason"] or "") > 90 else ""}</td></tr>'
        for row in rows
    )
    return ('<table class="inv"><tr><th>송장</th><th>공급사</th><th>송장일</th><th class="n">합계</th><th>상태</th><th>결정한 쪽</th><th>근거</th></tr>'
            f"{body}</table>")


def page_index(message=""):
    rows = invoices()
    by = lambda state: [row for row in rows if row["state"] == state]  # noqa: E731
    cards = "".join(f'<div class="card"><b>{len(by(state))}</b>{LABEL[state]}</div>'
                    for state in ("escalate", "hold", "ask_supplier", "approve", "reject", None))
    suppliers = tools._rows(
        """SELECT s.name, COUNT(*) AS total, SUM(f.decided_by = 'rule') AS by_rule, SUM(f.decided_by = 'agent') AS by_agent,
                  SUM(f.decided_by = 'agent' AND f.decision = 'ask_supplier') AS asked,
                  SUM(f.decided_by = 'agent' AND f.decision = 'hold') AS held,
                  SUM(f.decided_by = 'agent' AND f.decision = 'escalate') AS escalated
           FROM invoices i JOIN suppliers s ON s.id = i.supplier_id
           JOIN decisions f ON f.id = (SELECT MIN(id) FROM decisions WHERE invoice_id = i.id)
           GROUP BY s.id ORDER BY by_agent * 1.0 / COUNT(*) DESC, s.name"""
    )
    supplier_rows = "".join(
        f'<tr><td>{escape(row["name"])}</td><td class="n">{row["total"]}</td><td class="n">{row["by_rule"]}</td>'
        f'<td class="n">{row["by_agent"]}</td><td class="n">{100 * row["by_agent"] / row["total"]:.0f}%</td>'
        f'<td class="n">{row["asked"]}</td><td class="n">{row["held"]}</td><td class="n">{row["escalated"]}</td></tr>'
        for row in suppliers
    )
    todo = by(None)
    stock_rows = "".join(
        f'<tr><td>{escape(row["part_no"])} {escape(row["name"])}</td><td class="n">{row["on_hand"]:,}</td><td class="n">{row["on_order"]:,}</td>'
        f'<td class="n">{row["requested"]:,}</td><td class="n">{row["safety_stock"]:,}</td>'
        f'<td>{"<span class=\"tag escalate\">부족</span>" if row["short"] else ""}</td></tr>'
        for row in purchasing.stock_status()
    )
    requests = tools._rows(
        """SELECT pr.id, i.part_no, i.name, pr.qty, i.unit, pr.need_by, pr.status, pr.po_id
           FROM purchase_requests pr JOIN items i ON i.id = pr.item_id ORDER BY pr.id DESC""")
    request_rows = "".join(
        f'<tr><td>PR-{row["id"]}</td><td>{escape(row["part_no"])} {escape(row["name"])}</td><td class="n">{row["qty"]:,} {escape(row["unit"])}</td>'
        f'<td>{escape(row["need_by"])}</td><td>{REQUEST[row["status"]]}</td><td>{escape(row["po_id"] or "")}</td></tr>'
        for row in requests
    )
    schedule = purchasing.payment_schedule()
    pay_rows = "".join(
        f'<tr><td><a href="/invoice/{escape(row["id"])}">{escape(row["id"])}</a></td><td>{escape(row["supplier_name"])}</td>'
        f'<td>{escape(row["payment_terms"] or "")}</td><td>{row["due"] or "조건 확인 필요"}</td><td class="n">{won(row["total_amount"])}</td></tr>'
        for row in schedule
    )
    run_all = ('<form method="post" action="/process-all"><button>미처리 송장 모두 처리</button> '
               '<span class="sub">불일치가 있는 건은 에이전트를 부른다(과금, 건당 10~20초).</span></form>') if todo else ""
    body = (
        "<h1>구매–지급 예외 송장 현황</h1>"
        '<p class="sub">정상 건은 규칙이 자동 승인하고, 어긋난 건만 에이전트가 조사한다. 넘어온 건은 담당자가 정한다.</p>'
        f'<div class="cards">{cards}</div>'
        f"<h2>담당자 처리함</h2>{invoice_table(by('escalate'), '담당자가 볼 건이 없습니다.')}"
        f"<h2>보류 중 (입고를 기다림)</h2>{invoice_table(by('hold'), '보류 중인 건이 없습니다.')}"
        f"<h2>공급사 문의</h2>{invoice_table(by('ask_supplier'), '공급사에 문의할 건이 없습니다.')}"
        f"<h2>미처리</h2>{invoice_table(todo, '처리하지 않은 송장이 없습니다.')}{run_all}"
        "<h2>재고와 구매 요청</h2>"
        + (f'<table><tr><th>품목</th><th class="n">재고</th><th class="n">발주 잔량</th><th class="n">요청 중</th><th class="n">안전 재고</th><th></th></tr>{stock_rows}</table>'
           '<form method="post" action="/check-stock"><p><button>재고 점검</button> '
           '<span class="sub">재고 + 발주 잔량 + 요청 중인 수량이 안전 재고보다 적은 품목에 구매 요청을 만든다(규칙).</span></p></form>' if stock_rows
           else '<p class="empty">재고를 관리하는 품목이 없습니다.</p>')
        + (f'<table><tr><th>요청</th><th>품목</th><th class="n">수량</th><th>필요일</th><th>상태</th><th>발주서</th></tr>{request_rows}</table>' if request_rows else "")
        + "<h2>지급 예정</h2>"
        + (f'<p class="sub">승인됐고 아직 지급하지 않은 송장. 합계 {won(sum(row["total_amount"] for row in schedule))}.</p>'
           f'<table><tr><th>송장</th><th>공급사</th><th>지급 조건</th><th>지급 예정일</th><th class="n">금액</th></tr>{pay_rows}</table>' if schedule
           else '<p class="empty">지급할 송장이 없습니다.</p>')
        + "<h2>공급사별 예외 현황</h2>"
        + ('<p class="sub">처음 판단 기준. 예외 비율이 높은 공급사부터.</p><table><tr><th>공급사</th><th class="n">처리한 송장</th>'
           '<th class="n">규칙이 결정</th><th class="n">에이전트로 넘어감</th><th class="n">예외 비율</th><th class="n">공급사 문의</th>'
           f'<th class="n">보류</th><th class="n">담당자에게</th></tr>{supplier_rows}</table>' if suppliers
           else '<p class="empty">아직 처리한 송장이 없습니다.</p>')
        + f"<h2>전체 송장</h2>{invoice_table(rows, '송장이 없습니다.')}"
    )
    return layout("구매–지급 예외 송장 현황", body, message)


def page_invoice(invoice_id, message=""):
    invoice = tools.get_invoice(invoice_id)
    state = state_of(invoice_id)
    supplier = tools._rows("SELECT name, payment_terms FROM suppliers WHERE id = ?", invoice["supplier_id"])[0]
    lines = "".join(
        f'<tr><td>{escape(line["po_id"])}</td><td>{escape(line["part_no"])} {escape(line["item_name"])}</td>'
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
    trail = ""
    for row in decisions:
        calls = json.loads(row["tool_calls"] or "[]")
        looked = "".join(f"<pre>{escape(call['tool'])}({escape(json.dumps(call['input'], ensure_ascii=False))})\n→ {escape(str(call['result']))}</pre>"
                         for call in calls)
        trail += (f'<div class="box">{tag(row["decision"])} <b>{WHO[row["decided_by"]]}</b> <span class="sub">{escape(row["created_at"])} (UTC)</span>'
                  f'<p class="reason">{escape(row["reason"])}</p>'
                  + (f'<p><b>공급사 문의 초안</b></p><p class="reason">{escape(row["supplier_message"])}</p>' if row["supplier_message"] else "")
                  + (f"<details><summary>조회한 자료 {len(calls)}건</summary>{looked}</details>" if calls else "") + "</div>")
    action = ""
    if state == "escalate":
        action = (f'<h2>담당자 결정</h2><form class="box" method="post" action="/review"><input type="hidden" name="invoice_id" value="{escape(invoice_id)}">'
                  '<label for="note">사유 (필수)</label><textarea id="note" name="note" rows="2" required></textarea><p>'
                  '<button class="go" name="action" value="approve">승인</button> <button class="no" name="action" value="reject">반려</button></p></form>')
    elif state is None:
        action = (f'<form method="post" action="/process"><input type="hidden" name="invoice_id" value="{escape(invoice_id)}">'
                  '<button>이 송장 처리</button> <span class="sub">불일치가 있으면 에이전트를 부른다(과금).</span></form>')
    body = (
        f'<p><a href="/">← 현황으로</a></p><h1>{escape(invoice_id)} {tag(state)}</h1>'
        f'<p class="sub">{escape(supplier["name"])} · 송장 번호 {escape(invoice["invoice_no"])} · 송장일 {escape(invoice["invoice_date"])} · '
        f'합계 {won(invoice["total_amount"])} · 지급 조건 {escape(supplier["payment_terms"] or "없음")}</p>'
        f'<table><tr><th>발주서</th><th>품목</th><th class="n">청구 수량</th><th class="n">청구 단가</th></tr>{lines}</table>'
        f"<h2>발주서와 입고</h2>{orders}{action}"
        f"<h2>처리 이력</h2>{trail or '<p class=\"empty\">아직 처리하지 않았습니다.</p>'}"
    )
    return layout(invoice_id, body, message)


# 서버 ----------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    settings = None
    busy = threading.Lock()  # 처리 요청은 한 번에 하나만: 버튼을 두 번 눌러도 같은 송장을 두 번 처리하지 않는다

    def send(self, html, status=200):
        data = html.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        try:
            found = re.fullmatch(r"/invoice/([\w-]+)", self.path)
            if self.path == "/":
                self.send(page_index())
            elif found:
                self.send(page_invoice(found.group(1)))
            else:
                self.send(layout("없는 주소", '<p>없는 주소입니다. <a href="/">현황으로</a></p>'), 404)
        except ValueError as error:
            self.send(layout("오류", f'<p>{escape(str(error))} <a href="/">현황으로</a></p>'), 404)

    def do_POST(self):
        # shortcut: 로그인과 CSRF 방어가 없다. 127.0.0.1에서 혼자 쓰는 시연용이라서다. 여러 사람이 쓰게 되면 둘 다 넣어야 한다.
        size = int(self.headers.get("Content-Length") or 0)
        form = {key: values[0] for key, values in parse_qs(self.rfile.read(size).decode()).items()}
        invoice_id = form.get("invoice_id", "")
        try:
            with self.busy:
                message = self.act(form, invoice_id)
            if message is None:
                return self.send(layout("없는 주소", "<p>없는 주소입니다.</p>"), 404)
        except ValueError as error:
            message = f"처리하지 못했습니다: {error}"
        except Exception as error:  # noqa: BLE001  모델 호출 오류(키, 한도, 연결)를 화면에 보여 준다
            message = f"에이전트 호출에 실패했습니다: {type(error).__name__}: {error}"
        self.send(page_invoice(invoice_id, message) if invoice_id and self.path in ("/review", "/receipt", "/process") else page_index(message))

    def act(self, form, invoice_id):
        """요청을 실행하고 화면에 보여 줄 안내문을 돌려준다. 없는 주소면 None."""
        if self.path == "/review":
            review(invoice_id, form.get("action"), form.get("note", ""))
            return "담당자 결정을 기록했습니다."
        if self.path == "/receipt":
            if not (form.get("po_line_id", "").isdigit() and form.get("qty", "").isdigit()):
                raise ValueError("입고 수량은 숫자로 적어야 합니다")
            again = add_receipt(int(form["po_line_id"]), form.get("received_date", ""), int(form["qty"]), self.settings)
            return "입고를 등록했습니다. " + (f"보류 중이던 {', '.join(again)}을(를) 다시 처리했습니다." if again else "다시 처리할 보류 송장은 없습니다.")
        if self.path == "/process":
            # shortcut: 에이전트 호출이 끝날 때까지 화면이 기다린다(건당 10~20초). 건수가 많아지면 백그라운드 작업으로 바꾼다.
            process(invoice_id, self.settings)
            return "송장을 처리했습니다."
        if self.path == "/check-stock":
            made = purchasing.create_requests(date.today(), purchasing.load_settings())
            return f"구매 요청 {len(made)}건을 만들었습니다." if made else "모자란 품목이 없습니다."
        if self.path == "/process-all":
            todo = [row["id"] for row in invoices() if row["state"] is None]
            for each in todo:
                process(each, self.settings)
            return f"송장 {len(todo)}건을 처리했습니다."
        return None

    def log_message(self, *args):  # 요청마다 찍히는 기본 로그를 끈다
        pass


def main():
    if not tools.DB_PATH.exists():
        sys.exit("p2p.db가 없습니다. 먼저 .venv/bin/python seed.py를 실행하세요.")
    Handler.settings = rules.load_settings()
    # 스레드 서버: 브라우저가 미리 열어 둔 빈 연결이 다른 요청을 막지 않게 한다. 127.0.0.1이라 이 컴퓨터에서만 열린다.
    server = ThreadingHTTPServer(("127.0.0.1", 8000), Handler)
    print("http://127.0.0.1:8000 에서 열립니다. 끝내려면 Ctrl+C.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
