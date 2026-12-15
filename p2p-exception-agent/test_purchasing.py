"""구매 쪽 규칙 점검. 모델을 부르지 않는다. 실행: .venv/bin/python test_purchasing.py"""
import tempfile
from datetime import date
from pathlib import Path

import agent
import purchasing
import seed
import tools

assert purchasing.due_date("송장일로부터 30일", "2026-11-15") == date(2026, 12, 15)
assert purchasing.due_date("월말 마감 익월 말 지급", "2026-01-31") == date(2026, 2, 28)
assert purchasing.due_date("월말 마감 익월 말 지급", "2026-12-05") == date(2027, 1, 31)   # 해가 넘어간다
assert purchasing.due_date("현금", "2026-12-05") is None and purchasing.due_date(None, "2026-12-05") is None

original = tools.DB_PATH
with tempfile.TemporaryDirectory() as folder:
    tools.DB_PATH = Path(folder) / "test.db"
    seed.build(tools.DB_PATH)
    stock = {row["item_id"]: row for row in purchasing.stock_status()}
    # I05: 재고 12는 안전 재고 20보다 적지만, 열린 발주서 두 건의 미입고 20 + 150이 있어 모자라지 않는다
    assert stock["I05"]["on_order"] == 170 and not stock["I05"]["short"], stock["I05"]
    assert stock["I01"]["short"] and stock["I03"]["short"] and not stock["I02"]["short"]

    made = purchasing.create_requests(date(2026, 12, 5), {"need_by_days": 10})
    requests = tools._rows("SELECT item_id, qty, need_by, status FROM purchase_requests ORDER BY id")
    assert len(made) == 2 and [r["item_id"] for r in requests] == ["I01", "I03"], requests
    assert requests[0] == {"item_id": "I01", "qty": 5000, "need_by": "2026-12-15", "status": "open"}
    assert purchasing.create_requests(date(2026, 12, 6), {"need_by_days": 10}) == []   # 이미 요청한 품목은 다시 만들지 않는다

    line = tools.get_purchase_order("PO-1006")["lines"][0]
    purchasing.receive(line["po_line_id"], "2026-12-05", 20)
    after = {row["item_id"]: row for row in purchasing.stock_status()}["I05"]
    assert after["on_hand"] == 32 and after["on_order"] == 150, after

    # 지급 예정표: 최신 결정이 승인인 송장만, 지급 예정일이 빠른 순
    assert purchasing.payment_schedule() == []
    for invoice_id, decision in (("INV-1001", "approve"), ("INV-1003", "approve"), ("INV-1006", "ask_supplier")):
        agent.record(invoice_id, {"decision": decision, "reason": "점검", "supplier_message": "", "tool_calls": []}, "rule")
    schedule = purchasing.payment_schedule()
    assert [row["id"] for row in schedule] == ["INV-1001", "INV-1003"], schedule
    assert schedule[0]["due"] == date(2026, 11, 30) and schedule[1]["due"] == date(2026, 12, 14), schedule

    # 지급 실행: 기준일까지 예정된 건만, 한 번만
    assert purchasing.pay_due(date(2026, 11, 29)) == [] and purchasing.payments() == []
    assert purchasing.pay_due(date(2026, 11, 30)) == ["INV-1001"]
    assert [row["id"] for row in purchasing.payment_schedule()] == ["INV-1003"]
    assert purchasing.pay_due(date(2027, 1, 1)) == ["INV-1003"] and purchasing.pay_due(date(2027, 1, 1)) == []
    assert [(row["id"], row["paid_date"]) for row in purchasing.payments()] == [("INV-1003", "2027-01-01"), ("INV-1001", "2026-11-30")]
tools.DB_PATH = original
print("ok")
