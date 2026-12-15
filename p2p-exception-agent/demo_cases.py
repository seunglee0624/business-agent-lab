"""시연용 데이터: 개발용 송장 사례, 재고, 공급사별 과거 송장 이력. seed.py가 p2p.db를 만들 때 쓴다.

개발용 사례의 날짜(10월)를 SHIFT일만큼 뒤로 밀어 쓴다. 그대로 두면 화면의 지급 예정일이 이미 지난 날짜로 나온다.
계약 단가의 기간도 같이 밀어서 규칙 결과는 dev_cases.py 때와 같다. dev_cases.py와 평가용 사례는 바뀌지 않는다.
공급사 송장 번호에 든 월도 옮긴 날짜에 맞춘다(DS-2610-031 → DS-2611-031).
과거 송장 이력(9월)은 seed.py가 만들며 옮기지 않는다. 맨 아래에 시연에만 쓰는 사례 다섯 건을 더한다. 구매 요청은 넣지 않는다. 화면의 재고 점검으로 만든다.
"""
from datetime import date, timedelta

import sourcing_cases as base
from sourcing_cases import HISTORY, ITEMS, STOCK, SUPPLIER_ITEMS, SUPPLIERS  # noqa: F401  seed.py가 읽는다

SHIFT = 42  # 6주. 송장일이 11월 23일~12월 9일이 된다.


def _later(day):
    return day and (date.fromisoformat(day) + timedelta(days=SHIFT)).isoformat()


def _renumber(number, day):
    """공급사 송장 번호에 든 월(2610, -10-)을 옮긴 송장일의 월로 바꾼다."""
    day = date.fromisoformat(day)
    return number.replace("2610", day.strftime("%y%m")).replace("-10-", day.strftime("-%m-"))


CONTRACT_PRICES = [(supplier, item, price, _later(start), _later(end)) for supplier, item, price, start, end in base.CONTRACT_PRICES]
CASES = [{**case,
          "pos": [(po, supplier, _later(day), status, lines) for po, supplier, day, status, lines in case["pos"]],
          "receipts": [(po, item, _later(day), qty) for po, item, day, qty in case["receipts"]],
          "invoices": [(invoice, _renumber(number, _later(day)), _later(day), total, status, lines) for invoice, number, day, total, status, lines in case["invoices"]]}
         for case in base.CASES]

# 시연에만 더한 사례(2026-12-15). 날짜는 옮기지 않고 그대로 쓴다. dev_cases.py와 평가용 사례에는 없고 정답을 확정한 적도 없다.
# 발주서는 모두 closed라 재고 점검의 발주 잔량에 들어가지 않는다.
CASES += [
    {"case": "X01", "type": "정상, 지급 예정일이 이미 지남(12-12)",
     "pos": [("PO-1012", "S04", "2026-11-02", "closed", [("I04", 3000, 82)])],
     "receipts": [("PO-1012", "I04", "2026-11-10", 3000)],
     "invoices": [("INV-1012", "DA-2611-014", "2026-11-12", 246000, "received", [("PO-1012", "I04", 3000, 82)])]},
    {"case": "X02", "type": "두 품목의 단가가 뒤바뀜(평가 5-24의 새 유형)",
     "pos": [("PO-1013", "S01", "2026-11-20", "closed", [("I01", 4000, 120), ("I04", 2500, 85)])],
     "receipts": [("PO-1013", "I01", "2026-11-27", 4000), ("PO-1013", "I04", "2026-11-27", 2500)],
     "invoices": [("INV-1013", "DS-2612-006", "2026-12-02", 640000, "received", [("PO-1013", "I01", 4000, 85), ("PO-1013", "I04", 2500, 120)])]},
    {"case": "X03", "type": "부가세가 포함된 합계(평가 5-19의 지저분한 서류)",
     "pos": [("PO-1014", "S05", "2026-11-24", "closed", [("I02", 120, 2500)])],
     "receipts": [("PO-1014", "I02", "2026-12-01", 120)],
     "invoices": [("INV-1014", "KM-2612-002", "2026-12-04", 330000, "received", [("PO-1014", "I02", 120, 2500)])]},
    {"case": "X04", "type": "정상(동아패스너)",
     "pos": [("PO-1015", "S04", "2026-11-18", "closed", [("I01", 2000, 112)])],
     "receipts": [("PO-1015", "I01", "2026-11-30", 2000)],
     "invoices": [("INV-1015", "DA-2612-003", "2026-12-02", 224000, "received", [("PO-1015", "I01", 2000, 112)])]},
    {"case": "X05", "type": "정상(케이엠베어링)",
     "pos": [("PO-1016", "S05", "2026-11-25", "closed", [("I02", 80, 2500)])],
     "receipts": [("PO-1016", "I02", "2026-11-29", 80)],
     "invoices": [("INV-1016", "KM-2612-005", "2026-12-03", 200000, "received", [("PO-1016", "I02", 80, 2500)])]},
]
