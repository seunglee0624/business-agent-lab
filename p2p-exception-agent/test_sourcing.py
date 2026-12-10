"""발주 에이전트 점검. 가짜 모델을 쓴다. 실행: .venv/bin/python test_sourcing.py"""
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS

import purchasing
import seed
import sourcing
import sourcing_cases as cases
import tools

settings = purchasing.load_settings()


def fake(decision, supplier_id):
    lookup = NS(type="tool_use", id="0", name="get_supplier_options", input={"request_id": 1, "order_date": cases.TODAY})
    submit = NS(type="tool_use", id="1", name="submit_order_decision",
                input={"decision": decision, "supplier_id": supplier_id, "reason": "가짜 근거", "warning": ""})
    replies = iter([NS(stop_reason="tool_use", content=[lookup]), NS(stop_reason="tool_use", content=[submit])])
    return NS(messages=NS(create=lambda **request: next(replies)))


original = tools.DB_PATH
with tempfile.TemporaryDirectory() as folder:
    tools.DB_PATH = Path(folder) / "test.db"
    seed.build(tools.DB_PATH, cases)

    # 조회 도구: 프로그램이 날짜, 후보 여부, 단가 차이를 계산한다
    options = {row["supplier_id"]: row for row in sourcing.get_supplier_options(1, cases.TODAY)}   # 오링 3000, 필요일 12-20
    assert options["S04"]["eligible"] and options["S04"]["price_over_lowest_eligible_pct"] == 0
    assert options["S01"]["price_over_lowest_eligible_pct"] == 3.66 and options["S01"]["order_total"] == 255000
    late = {row["supplier_id"]: row for row in sourcing.get_supplier_options(3, cases.TODAY)}       # 볼트, 필요일 12-10
    assert late["S04"]["earliest_delivery"] == "2026-12-15" and not late["S04"]["eligible"]
    assert late["S01"]["eligible"] and late["S01"]["price_over_lowest_eligible_pct"] == 0           # 후보 안에서만 비교한다
    assert not {row["supplier_id"]: row for row in sourcing.get_supplier_options(4, cases.TODAY)}["S04"]["meets_min_order_qty"]
    history = sourcing.get_supplier_history("S04")
    assert (history["invoice_count"], history["ask_supplier_count"], history["exception_rate_pct"]) == (10, 4, 40.0)
    assert sourcing.get_supplier_history("S05")["invoice_count"] == 3

    # 발주: 발주서가 생기고 요청이 발주함으로 바뀐다
    result = sourcing.process(1, cases.TODAY, settings, fake("order", "S01"))
    order = tools.get_purchase_order("PO-R001")
    assert result["decision"] == "order" and order["supplier_id"] == "S01" and order["lines"][0]["unit_price"] == 85
    assert sourcing._request(1)["status"] == "ordered"
    try:
        sourcing.process(1, cases.TODAY, settings, fake("order", "S01"))
        raise AssertionError("이미 발주한 요청을 다시 처리했다")
    except ValueError:
        pass

    # 한도를 넘는 발주와 없는 공급사는 프로그램이 담당자에게 넘긴다
    over = sourcing.process(6, cases.TODAY, settings, fake("order", "S03"))
    assert over["decision"] == "escalate" and over["reason"].startswith("[프로그램]") and sourcing._request(6)["status"] == "escalated"
    wrong = sourcing.process(2, cases.TODAY, settings, fake("order", "S02"))   # S02는 볼트를 공급하지 않는다
    assert wrong["decision"] == "escalate" and sourcing._request(2)["status"] == "escalated"
    late = sourcing.process(3, cases.TODAY, settings, fake("order", "S04"))    # 필요일을 못 맞추는 공급사: 후보가 아니다
    assert late["decision"] == "escalate" and "필요일" in late["reason"] and sourcing._request(3)["status"] == "escalated"
    with sourcing.closing(sourcing.sqlite3.connect(tools.DB_PATH)) as db, db:  # 필요일이 날짜가 아닌 요청: 예외 대신 넘긴다
        db.execute("UPDATE purchase_requests SET need_by = '미정' WHERE id = 4")
    unknown = sourcing.process(4, cases.TODAY, settings, fake("order", "S01"))
    assert unknown["decision"] == "escalate" and unknown["reason"].startswith("[프로그램]")
    assert len(tools._rows("SELECT id FROM sourcing_decisions")) == 5
    assert sourcing.get_supplier_options(5, cases.TODAY.replace("-", "")) == sourcing.get_supplier_options(5, cases.TODAY)  # 날짜 형식이 달라도 같다
tools.DB_PATH = original
print("ok")
