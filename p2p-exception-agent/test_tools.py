"""조회 도구 점검. 실행(이 폴더에서): .venv/bin/python test_tools.py

여기 행들은 도구 동작만 확인하는 임시 데이터다. 개발·평가용 시나리오가 아니다.
"""
import sqlite3

import tools
from testdb import temp_db

with temp_db():
    po = tools.get_purchase_order("PO1")
    assert po["supplier_name"] == "테스트공급사" and po["lines"][0]["qty"] == 100

    # 분할 입고: 두 행이 날짜순으로 나온다
    assert [r["qty"] for r in tools.get_receipts("PO1")] == [40, 60]
    assert isinstance(tools.get_receipts("PO2"), str)

    # 계약 단가: 기간 경계일과 종료일 없는 계약
    assert tools.get_contract_price("S1", "I1", "2026-06-30")[0]["unit_price"] == 100
    assert tools.get_contract_price("S1", "I1", "2026-07-01")[0]["unit_price"] == 110
    assert isinstance(tools.get_contract_price("S1", "I1", "2025-12-31"), str)
    assert tools.get_contract_price("S1", "P-001", "2026-07-01")[0]["unit_price"] == 110  # 부품 번호로도 조회된다
    assert tools.get_contract_price("S1", "I1", "20260701")[0]["unit_price"] == 110      # 날짜 형식이 달라도 같은 답
    import agent
    assert agent.run_tool("get_purchase_order", {"po_id": ["없음"]})[1]                    # 목록 같은 인자는 오류로 돌려준다

    # 송장 한 장이 발주서 두 건을 청구한다
    assert {line["po_id"] for line in tools.get_invoice("INV1")["lines"]} == {"PO1", "PO2"}
    assert [inv["id"] for inv in tools.get_past_invoices("S1")] == ["INV2", "INV1"]
    assert [inv["id"] for inv in tools.get_past_invoices("S1", "PO1")] == ["INV1"]
    assert isinstance(tools.get_past_invoices("S2"), str)

    for call in (lambda: tools.get_purchase_order("없음"), lambda: tools.get_contract_price("S1", "I1", "7월 1일"),
                 lambda: tools.get_contract_price("S1", "없는품목", "2026-07-01"),
                 lambda: tools.get_contract_price("없는공급사", "I1", "2026-07-01")):
        try:
            call()
            raise AssertionError("ValueError expected")
        except ValueError:
            pass

    # 조회 전용: 도구 경로로는 쓸 수 없다
    try:
        tools._rows("DELETE FROM receipts")
        raise AssertionError("write should fail")
    except sqlite3.OperationalError:
        pass

    # 등록: 정의와 함수가 짝이 맞는다
    assert [t["name"] for t in tools.TOOLS] == list(tools.FUNCTIONS)

print("ok")
