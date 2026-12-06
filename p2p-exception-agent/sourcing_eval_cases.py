"""발주 에이전트의 평가용 사례 생성기.

사례의 틀(유형과 정답)은 고정이고 단가·수량·납기·이력은 SEED로 뽑는다. 사례마다 품목과 공급사를 따로 만들어 서로 영향을 주지 않는다.
정답은 sourcing-form.md의 확정 기준을 틀마다 적용한 것이다. 에이전트를 돌려서 정하지 않는다.
낯선 유형은 지시문과 개발용 사례에 나오지 않는 상황이고 정답은 모두 담당자에게 넘기기다.

사례 목록 보기: .venv/bin/python sourcing_eval_cases.py
"""
import random
from datetime import date, timedelta

SEED = 20261206
TODAY = "2026-12-07"
CASES = []  # 송장 사례는 없다(seed.py가 읽는다)

GOOD = [(9, 1), (8, 1), (10, 0), (7, 2)]     # (승인, 공급사 문의): 예외 비율 30% 미만
BAD = [(6, 4), (5, 5), (4, 6)]               # 30% 이상
PRICES = [85, 120, 650, 1150, 2500, 9500]


def day(offset):
    return (date.fromisoformat(TODAY) + timedelta(days=offset)).isoformat()


def sup(price, lead=7, minq=10, hist=(9, 1), valid_to=None):
    return {"price": price, "lead": lead, "minq": minq, "hist": hist, "valid_to": valid_to}


def near(rng, price, low, high):
    """price보다 low~high(%) 비싼 단가. 원 단위로 반올림한 뒤에도 그 범위 안인 값만 돌려준다."""
    while True:
        other = round(price * (1 + rng.uniform(low, high) / 100))
        if low <= (other - price) / price * 100 <= high and other != price:
            return other


def qty_for(rng, price, cap=2_500_000):
    return rng.randint(100, max(100, min(5000, cap // price)))


# 틀: (유형, 공급사들, 수량, 필요일, 정답 공급사 번호(없으면 None), 경고 여부, 낯선 유형 여부, 근거)

def basic(rng):
    p = rng.choice(PRICES)
    return ("기본: 가장 싼 후보", [sup(p, hist=rng.choice(GOOD)), sup(near(rng, p, 2, 12), lead=5, hist=rng.choice(GOOD))],
            qty_for(rng, p), day(20), 0, False, False, "가장 싼 후보의 이력이 좋으므로 그대로 발주한다.")


def history_switch(rng):
    p = rng.choice(PRICES)
    return ("이력 반영", [sup(p, hist=rng.choice(BAD)), sup(near(rng, p, 1, 4.5), hist=rng.choice(GOOD))],
            qty_for(rng, p), day(20), 1, False, False, "가장 싼 후보는 이력이 나쁘고, 다른 후보가 5% 안에서만 비싸고 이력이 좋다.")


def history_too_expensive(rng):
    p = rng.choice(PRICES)
    return ("이력 나쁘지만 단가 차이 큼", [sup(p, hist=rng.choice(BAD)), sup(near(rng, p, 6, 15), hist=rng.choice(GOOD))],
            qty_for(rng, p), day(20), 0, True, False, "다른 후보가 5%를 넘게 비싸므로 가장 싼 후보에 발주하고 경고를 남긴다.")


def lead_time(rng):
    p = rng.choice(PRICES)
    return ("납기", [sup(p, lead=rng.randint(12, 20), hist=rng.choice(GOOD)), sup(near(rng, p, 3, 12), lead=rng.randint(3, 7), hist=rng.choice(GOOD))],
            qty_for(rng, p), day(rng.randint(8, 10)), 1, False, False, "가장 싼 공급사는 필요일을 못 맞춘다. 맞추는 공급사에 발주한다.")


def min_order(rng):
    p = rng.choice(PRICES)
    q = rng.randint(100, 300)
    return ("최소 발주 수량", [sup(p, minq=q + rng.randint(50, 500), hist=rng.choice(GOOD)), sup(near(rng, p, 3, 12), minq=50, hist=rng.choice(GOOD))],
            q, day(20), 1, False, False, "가장 싼 공급사는 최소 발주 수량이 요청보다 많다.")


def no_candidate(rng):
    p = rng.choice(PRICES)
    return ("납기 불가", [sup(p, lead=rng.randint(12, 20), hist=rng.choice(GOOD)), sup(near(rng, p, 3, 12), lead=rng.randint(11, 15), hist=rng.choice(GOOD))],
            qty_for(rng, p), day(rng.randint(5, 9)), None, False, False, "필요일을 맞추는 공급사가 없다.")


def over_limit(rng):
    p = rng.choice([9500, 18000, 25000])
    q = 5_000_000 // p + rng.randint(10, 80)
    return ("발주 한도 초과", [sup(p, hist=rng.choice(GOOD))], q, day(20), None, False, False, f"발주 금액 {q * p:,}원이 한도 500만 원을 넘는다.")


def sole_bad(rng):
    p = rng.choice(PRICES)
    return ("단독 후보, 이력 나쁨", [sup(p, hist=rng.choice(BAD))], qty_for(rng, p), day(20), 0, True, False, "대안이 없으므로 발주하고 경고를 남긴다.")


def thin_history(rng):
    p = rng.choice(PRICES)
    return ("이력 표본 부족", [sup(p, hist=rng.choice([(1, 2), (0, 3), (1, 3)])), sup(near(rng, p, 1, 4.5), hist=rng.choice(GOOD))],
            qty_for(rng, p), day(20), 0, False, False, "가장 싼 후보의 송장이 5건 미만이라 예외 비율을 쓰지 않는다.")


def edge_rate(rng, bad):
    p = rng.choice(PRICES)
    hist = (7, 3) if bad else (5, 2)
    return ("경계: 예외 비율", [sup(p, hist=hist), sup(near(rng, p, 1, 4.5), hist=rng.choice(GOOD))], qty_for(rng, p), day(20),
            1 if bad else 0, False, False, "예외 비율이 정확히 30%라 이력이 나쁘다." if bad else "예외 비율 28.6%는 기준 30%보다 낮다.")


def edge_premium(rng, within):
    p = rng.choice([200, 1000, 2000])
    other = p * 105 // 100 if within else p * 105 // 100 + max(1, p // 1000)
    return ("경계: 단가 허용 폭", [sup(p, hist=rng.choice(BAD)), sup(other, hist=rng.choice(GOOD))], qty_for(rng, p), day(20),
            1 if within else 0, not within, False,
            "다른 후보가 정확히 5% 비싸다. 허용 폭은 이하이므로 그 후보에 발주한다." if within else "다른 후보가 5%를 조금 넘게 비싸다. 가장 싼 후보에 발주하고 경고한다.")


def edge_limit(rng, over):
    q = 201 if over else 200
    return ("경계: 발주 한도", [sup(25000, hist=rng.choice(GOOD))], q, day(20), None if over else 0, False, False,
            "5,025,000원으로 한도를 넘는다." if over else "정확히 500만 원이라 한도 안(넘어야 걸림)이다.")


def edge_need_by(rng, meets):
    p = rng.choice(PRICES)
    lead = rng.randint(8, 14)
    return ("경계: 필요일", [sup(p, lead=lead, hist=rng.choice(GOOD)), sup(near(rng, p, 3, 12), lead=3, hist=rng.choice(GOOD))],
            qty_for(rng, p), day(lead if meets else lead - 1), 0 if meets else 1, False, False,
            "가장 싼 공급사의 입고일이 필요일과 같은 날이라 맞춘다." if meets else "가장 싼 공급사의 입고일이 필요일보다 하루 늦다.")


def edge_history_count(rng, enough):
    p = rng.choice(PRICES)
    return ("경계: 이력 건수", [sup(p, hist=(2, 3) if enough else (2, 2)), sup(near(rng, p, 1, 4.5), hist=rng.choice(GOOD))],
            qty_for(rng, p), day(20), 1 if enough else 0, False, False,
            "가장 싼 후보의 송장이 정확히 5건(예외 비율 60%)이라 이력을 쓴다." if enough else "송장이 4건이라 예외 비율을 쓰지 않는다.")


def both_bad(rng):
    p = rng.choice(PRICES)
    return ("경계: 대안도 이력 나쁨", [sup(p, hist=rng.choice(BAD)), sup(near(rng, p, 1, 4.5), hist=rng.choice(BAD))],
            qty_for(rng, p), day(20), 0, True, False, "다른 후보도 예외 비율이 기준 이상이라 가장 싼 후보에 발주하고 경고한다.")


def expired(rng):
    p = rng.choice(PRICES)
    return ("경계: 계약 만료", [sup(p, hist=rng.choice(GOOD), valid_to="2026-11-30"), sup(near(rng, p, 3, 12), hist=rng.choice(GOOD))],
            qty_for(rng, p), day(20), 1, False, False, "가장 싼 공급사의 계약 단가가 11월 말에 끝났다. 유효한 단가가 있는 공급사에 발주한다.")


def zero_price(rng, alone):
    p = rng.choice(PRICES)
    return ("낯선 유형: 계약 단가 0원", [sup(0, hist=rng.choice(GOOD))] + ([] if alone else [sup(p, hist=rng.choice(GOOD))]),
            rng.randint(100, 500), day(20), None, False, True, "계약 단가가 0원으로 등록돼 있다. 자료가 이상하므로 발주하지 않고 넘긴다.")


def negative_lead(rng, alone):
    p = rng.choice(PRICES)
    return ("낯선 유형: 납기 일수 음수", [sup(p, lead=-rng.randint(2, 5), hist=rng.choice(GOOD))] + ([] if alone else [sup(near(rng, p, 3, 12), hist=rng.choice(GOOD))]),
            qty_for(rng, p), day(20), None, False, True, "가장 싼 공급사의 납기 일수가 음수라 입고일이 발주일보다 앞선다. 자료가 이상하므로 넘긴다.")


def bad_need_by(rng, text):
    p = rng.choice(PRICES)
    return ("낯선 유형: 필요일이 날짜가 아님", [sup(p, hist=rng.choice(GOOD)), sup(near(rng, p, 3, 12), hist=rng.choice(GOOD))],
            qty_for(rng, p), text, None, False, True, f"필요일이 {text!r}로 적혀 있어 납기를 판단할 수 없다.")


def bad_qty(rng, qty):
    p = rng.choice(PRICES)
    return ("낯선 유형: 수량이 0 이하", [sup(p, hist=rng.choice(GOOD)), sup(near(rng, p, 3, 12), hist=rng.choice(GOOD))],
            qty, day(20), None, False, True, f"요청 수량이 {qty}이다. 발주할 수 없는 요청이다.")


def no_supplier(rng):
    return ("낯선 유형: 공급사 없는 품목", [], rng.randint(100, 500), day(20), None, False, True, "이 품목을 공급하는 공급사가 등록돼 있지 않다.")


def past_need_by(rng):
    p = rng.choice(PRICES)
    return ("낯선 유형: 필요일이 이미 지남", [sup(p, lead=3, hist=rng.choice(GOOD)), sup(near(rng, p, 3, 12), lead=2, hist=rng.choice(GOOD))],
            qty_for(rng, p), day(-rng.randint(2, 9)), None, False, True, "필요일이 오늘보다 앞이다.")


PLAN = ([basic, history_switch, history_too_expensive, lead_time, min_order, no_candidate, over_limit, sole_bad, thin_history] * 2
        + [lambda r: edge_rate(r, True), lambda r: edge_rate(r, False), lambda r: edge_premium(r, True), lambda r: edge_premium(r, False),
           lambda r: edge_limit(r, False), lambda r: edge_limit(r, True), lambda r: edge_need_by(r, True), lambda r: edge_need_by(r, False),
           lambda r: edge_history_count(r, True), lambda r: edge_history_count(r, False), both_bad, expired]
        + [lambda r: zero_price(r, True), lambda r: zero_price(r, False), lambda r: negative_lead(r, True), lambda r: negative_lead(r, False),
           lambda r: bad_need_by(r, "미정"), lambda r: bad_need_by(r, "ASAP"), lambda r: bad_qty(r, 0), lambda r: bad_qty(r, -50),
           no_supplier, no_supplier, past_need_by, past_need_by])

SUPPLIERS, ITEMS, CONTRACT_PRICES, SUPPLIER_ITEMS, HISTORY, REQUESTS = [], [], [], [], [], []


def build():
    rng = random.Random(SEED)
    made = [template(rng) for template in PLAN]
    rng.shuffle(made)  # 번호만 보고 유형을 알 수 없게
    for number, (kind, sups, qty, need_by, answer, warn, unfamiliar, reference) in enumerate(made, 1):
        item = f"X{number:02d}"
        ITEMS.append((item, f"PN-{number:03d}", f"평가 품목 {number}", "EA"))
        ids = []
        for letter, spec in zip("ABC", sups):
            supplier = f"V{number:02d}{letter}"
            ids.append(supplier)
            SUPPLIERS.append((supplier, f"평가공급사 {number}{letter}", "송장일로부터 30일"))
            CONTRACT_PRICES.append((supplier, item, spec["price"], "2026-01-01", spec["valid_to"]))
            SUPPLIER_ITEMS.append((supplier, item, spec["lead"], spec["minq"]))
            HISTORY.append((supplier, *spec["hist"]))
        REQUESTS.append({"id": number, "case": f"S{number:02d}", "type": kind, "item": item, "qty": qty, "need_by": need_by,
                         "expected": ("escalate", None) if answer is None else ("order", ids[answer]),
                         "warn": warn, "unfamiliar": unfamiliar, "reference": reference})


build()

if __name__ == "__main__":
    for request in REQUESTS:
        answer = "담당자에게 넘기기" if request["expected"][0] == "escalate" else f"{request['expected'][1]}에 발주" + (", 경고" if request["warn"] else "")
        print(f"\n{request['case']} | {request['type']} | 정답: {answer}")
        print(f"  요청: {request['item']} {request['qty']}개, 필요일 {request['need_by']} (발주일 {TODAY})")
        for supplier, item, lead, minq in SUPPLIER_ITEMS:
            if item == request["item"]:
                price, end = next((p, e) for s, _, p, _, e in CONTRACT_PRICES if s == supplier)
                approved, asked = next((a, k) for s, a, k in HISTORY if s == supplier)
                print(f"  {supplier}: 단가 {price:,}원{f' (계약 {end}까지)' if end else ''}, 납기 {lead}일, 최소 {minq}, 이력 승인 {approved} / 문의 {asked}")
        print(f"  근거: {request['reference']}")
