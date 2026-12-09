"""구매–지급 한 바퀴 점검: 재고 점검 → 구매 요청 → 발주 → 입고 → 송장 등록 → 송장 처리 → 지급 예정 → 다음 발주의 이력.

가짜 모델을 쓴다. 실행: .venv/bin/python test_cycle.py
"""
import tempfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace as NS

import demo_cases
import purchasing
import rules
import run
import seed
import sourcing
import tools

TODAY = "2026-12-08"


def fake(name, lookup, answer):
    replies = iter([NS(stop_reason="tool_use", content=[NS(type="tool_use", id="0", **lookup)]),
                    NS(stop_reason="tool_use", content=[NS(type="tool_use", id="1", name=name, input=answer)])])
    return NS(messages=NS(create=lambda **request: next(replies)))


def order(supplier):
    return fake("submit_order_decision", {"name": "get_supplier_options", "input": {"request_id": 1, "order_date": TODAY}},
                {"decision": "order" if supplier else "escalate", "supplier_id": supplier, "reason": "가짜", "warning": ""})


def raises(function, *args):
    try:
        function(*args)
    except ValueError:
        return True
    return False


original = tools.DB_PATH
with tempfile.TemporaryDirectory() as folder:
    tools.DB_PATH = Path(folder) / "cycle.db"
    seed.build(tools.DB_PATH, demo_cases)
    settings, buying = rules.load_settings(), purchasing.load_settings()

    # 1. 재고 점검: 볼트(I01)와 강판(I03)이 모자라 구매 요청 두 건
    bolt, steel = purchasing.create_requests(date.fromisoformat(TODAY), buying)
    assert sourcing._request(bolt)["item_id"] == "I01" and sourcing._request(steel)["item_id"] == "I03"

    # 2. 발주: 볼트는 에이전트가 대성정밀에 발주, 강판은 넘기고 담당자가 납기가 늦는 삼우스틸에 발주
    sourcing.process(bolt, TODAY, buying, order("S01"))
    sourcing.process(steel, TODAY, buying, order(""))
    assert sourcing._request(steel)["status"] == "escalated"
    assert raises(sourcing.review, steel, "order", "S03", " ", TODAY) and raises(sourcing.review, steel, "order", "S01", "사유", TODAY)  # 사유 없음, 강판을 팔지 않는 공급사
    assert raises(sourcing.review, bolt, "cancel", "", "사유", TODAY)                                                                     # 담당자 대기가 아닌 요청
    sourcing.review(steel, "order", "S03", "생산 일정을 5일 미루기로 함", TODAY)
    assert sourcing._request(steel)["status"] == "ordered" and tools.get_purchase_order(f"PO-R{steel:03d}")["supplier_id"] == "S03"
    po = tools.get_purchase_order(f"PO-R{bolt:03d}")
    line = po["lines"][0]
    assert (po["supplier_id"], line["qty"], line["unit_price"]) == ("S01", 5000, 120)
    assert not any(row["short"] for row in purchasing.stock_status() if row["item_id"] in ("I01", "I03"))   # 발주 잔량이 생겨 더는 모자라지 않다

    # 3. 입고: 재고가 늘어난다
    purchasing.receive(line["po_line_id"], "2026-12-15", 5000)
    assert {row["item_id"]: row for row in purchasing.stock_status()}["I01"]["on_hand"] == 6800

    # 4. 송장 등록과 처리: 서류가 맞으므로 규칙이 승인하고 지급 예정표에 오른다
    assert raises(purchasing.register_invoice, "PO-없음", "A-1", "2026-12-16", [(line["po_line_id"], 1, 1)])
    assert raises(purchasing.register_invoice, po["id"], "A-1", "2026-12-16", [(99999, 1, 1)])
    invoice = purchasing.register_invoice(po["id"], "DS-2612-001", "2026-12-16", [(line["po_line_id"], 5000, 120)])
    assert run.process(invoice, settings)[0] == "rule"
    due = {row["id"]: row for row in purchasing.payment_schedule()}[invoice]
    assert due["total_amount"] == 600000 and due["due"] == date(2027, 1, 31)                 # 대성정밀: 월말 마감 익월 말 지급

    # 담당자가 요청을 취소한다
    with sourcing.closing(sourcing.sqlite3.connect(tools.DB_PATH)) as db, db:
        extra = db.execute("INSERT INTO purchase_requests (item_id, qty, need_by, status) VALUES ('I02', 10, '2026-12-20', 'escalated')").lastrowid
    sourcing.review(extra, "cancel", "", "생산 계획 취소", TODAY)
    assert sourcing._request(extra)["status"] == "cancelled"
    assert tools._rows("SELECT decided_by, decision FROM sourcing_decisions WHERE request_id = ?", extra) == [{"decided_by": "human", "decision": "cancel"}]

    # 5. 이력이 다음 발주로 이어진다: 방금 처리한 송장이 대성정밀의 이력에 들어간다
    assert sourcing.get_supplier_history("S01")["invoice_count"] == 11
tools.DB_PATH = original
print("ok")
