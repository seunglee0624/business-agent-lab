"""시연용 데이터: 개발용 송장 사례, 재고, 공급사별 과거 송장 이력. seed.py가 p2p.db를 만들 때 쓴다.

개발용 사례의 날짜(10월)를 SHIFT일만큼 뒤로 밀어 쓴다. 그대로 두면 화면의 지급 예정일이 이미 지난 날짜로 나온다.
계약 단가의 기간도 같이 밀어서 규칙 결과는 dev_cases.py 때와 같다. dev_cases.py와 평가용 사례는 바뀌지 않는다.
공급사 송장 번호에 든 월도 옮긴 날짜에 맞춘다(DS-2610-031 → DS-2611-031).
과거 송장 이력(9월)은 seed.py가 만들며 옮기지 않는다. 구매 요청은 넣지 않는다. 화면의 재고 점검으로 만든다.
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
