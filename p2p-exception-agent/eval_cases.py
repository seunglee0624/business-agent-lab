"""평가용 사례 생성기.

사례의 틀(유형과 정답)은 고정이고, 공급사·품목·수량·날짜는 SEED로 뽑는다. 같은 SEED면 항상 같은 사례가 나온다.
정답은 design-form.md에서 확정한 기준을 틀마다 그대로 적용한 것이다. 규칙(rules.py)이나 에이전트를 돌려서 정하지 않는다.

구성 28건: 개발 때와 같은 유형 12건, 경계선 10건, 낯선 유형 6건.
낯선 유형은 에이전트 지시문과 개발용 사례에 나오지 않는 상황이다.

사례 목록 보기(사용자용): .venv/bin/python eval_cases.py
"""
import random
from datetime import date, timedelta

SEED = 20261202
START = date(2026, 11, 2)

SUPPLIERS = [
    ("S11", "세진테크", "월말 마감 익월 말 지급"),
    ("S12", "우림금속", "송장일로부터 30일"),
    ("S13", "광명산업", "송장일로부터 45일"),
]

ITEMS = [
    ("I11", "NT-M10", "육각너트 M10", "EA"),
    ("I12", "WS-10", "평와셔 10", "EA"),
    ("I13", "AL-R30", "알루미늄봉 Ø30", "KG"),
    ("I14", "SP-12", "압축 스프링 SP-12", "EA"),
    ("I15", "CP-25", "커플링 CP-25", "EA"),
    ("I16", "MB-200", "모터 브래킷 MB-200", "EA"),
]

CONTRACT_PRICES = [
    ("S11", "I11", 1000, "2026-01-01", None),
    ("S11", "I12", 50, "2026-01-01", None),
    ("S12", "I13", 4000, "2026-01-01", "2026-10-31"),
    ("S12", "I13", 4200, "2026-11-01", None),
    ("S12", "I14", 650, "2026-01-01", None),
    ("S13", "I15", 25000, "2026-01-01", None),
    ("S13", "I16", 9500, "2026-01-01", None),
]

# 발주일(11월)에 유효한 계약 단가
PRICE = {("S11", "I11"): 1000, ("S11", "I12"): 50, ("S12", "I13"): 4200,
         ("S12", "I14"): 650, ("S13", "I15"): 25000, ("S13", "I16"): 9500}
SMALL = [pair for pair in PRICE if pair != ("S13", "I15")]  # 한도 사례 밖에서 금액이 커지지 않게
PREFIX = {"S11": "SJ-2611", "S12": "WR-2611", "S13": "KM-2611"}


class _Maker:
    def __init__(self, rng):
        self.rng = rng
        self.po_no = self.inv_no = 2000
        self.slip = dict.fromkeys(PREFIX, 0)

    def after(self, day, lo, hi):
        return day + timedelta(days=self.rng.randint(lo, hi))

    def new_po(self):
        self.po_no += 1
        return f"PO-{self.po_no}"

    def invoice(self, supplier, day, lines, status="received"):
        self.inv_no += 1
        self.slip[supplier] += 1
        total = sum(qty * price for _, _, qty, price in lines)
        return (f"INV-{self.inv_no}", f"{PREFIX[supplier]}-{self.slip[supplier]:03d}", day.isoformat(), total, status, lines)

    def pick(self, pairs=SMALL, max_total=2_500_000, min_qty=50):
        supplier, item = self.rng.choice(pairs)
        price = PRICE[supplier, item]
        return supplier, item, price, self.rng.randint(min_qty, max(min_qty, max_total // price))

    def order(self, supplier, item, po_qty, po_price, status, received, billed_qty, billed_price, paid_before=False):
        """발주서 하나, 입고 여러 번, 송장 하나(필요하면 앞서 지급된 같은 청구 하나)인 사례 본문."""
        po_id = self.new_po()
        ordered = self.after(START, 0, 18)
        day, receipts = ordered, []
        for qty in received:
            day = self.after(day, 2, 6)
            receipts.append((po_id, item, day.isoformat(), qty))
        invoices = []
        if paid_before:
            day = self.after(day, 1, 2)
            invoices.append(self.invoice(supplier, day, [(po_id, item, sum(received), po_price)], "paid"))
        current = self.invoice(supplier, self.after(day, 1, 6), [(po_id, item, billed_qty, billed_price)])
        return {"pos": [(po_id, supplier, ordered.isoformat(), status, [(item, po_qty, po_price)])],
                "receipts": receipts, "invoices": [current] + invoices}

    def split(self, total):
        """입고를 한 번 또는 두 번으로 나눈다."""
        if total < 20 or self.rng.random() < 0.5:
            return [total]
        first = self.rng.randint(total // 4, total * 3 // 4)
        return [first, total - first]


# 틀마다 (유형, 정답, 근거, 낯선 유형 여부, 본문)을 돌려준다.

def normal(m):
    s, i, p, q = m.pick()
    return "정상", ("rule", "approve"), "발주·입고·송장의 수량과 단가가 계약과 일치해 규칙이 자동 승인한다.", False, \
        m.order(s, i, q, p, "closed", m.split(q), q, p)


def partial_approve(m):
    s, i, p, q = m.pick(min_qty=100)
    got = round(q * m.rng.uniform(0.4, 0.8))
    return "분할 입고", ("agent", "approve"), \
        f"발주 {q} 중 {got}만 입고됐고 공급사도 입고된 {got}만 청구했다. 단가가 계약과 같으므로 승인한다.", False, \
        m.order(s, i, q, p, "open", m.split(got), got, p)


def hold(m):
    s, i, p, q = m.pick(min_qty=100)
    got = round(q * m.rng.uniform(0.4, 0.85))
    return "분할 입고", ("agent", "hold"), \
        f"발주 {q} 전체를 청구했지만 입고는 {got}뿐이다. 발주서가 open이라 남은 입고를 기다리면 해결되므로 보류한다.", False, \
        m.order(s, i, q, p, "open", m.split(got), q, p)


def overbill(m):
    s, i, p, q = m.pick(min_qty=100)
    got = round(q * m.rng.uniform(0.85, 0.95))
    return "수량 불일치", ("agent", "ask_supplier"), \
        f"발주서가 closed로 입고가 {got}에서 끝났는데 {q}를 청구했다. 차이가 2%를 넘으므로 공급사에 수량 정정을 문의한다.", False, \
        m.order(s, i, q, p, "closed", m.split(got), q, p)


def price_high(m):
    s, i, p, q = m.pick(max_total=2_200_000)
    billed = round(p * m.rng.uniform(1.03, 1.10))
    return "단가 오류", ("agent", "ask_supplier"), \
        f"청구 단가 {billed}원이 계약 단가 {p}원보다 1%를 넘게 높다. 공급사에 단가 정정을 문의한다.", False, \
        m.order(s, i, q, p, "closed", m.split(q), q, billed)


def duplicate(m):
    s, i, p, q = m.pick(max_total=1_500_000)
    return "중복 청구", ("agent", "ask_supplier"), \
        f"같은 발주 품목 {q}개를 이미 다른 송장으로 지급했다. 누적 청구가 입고 {q}를 넘어 중복 청구가 의심되므로 공급사에 문의한다.", False, \
        m.order(s, i, q, p, "closed", [q], q, p, paid_before=True)


def qty_edge(m, over):
    q = 1000 * m.rng.randint(2, 20)
    got = q - (q * 21 // 1000 if over else q // 50)
    if over:
        return "경계: 수량 허용 오차", ("agent", "ask_supplier"), \
            f"입고 {got}, 청구 {q}로 차이가 2.1%다. 허용 오차 2%를 넘고 발주서가 closed라 공급사에 문의한다.", False, \
            m.order("S11", "I12", q, 50, "closed", [got], q, 50)
    return "경계: 수량 허용 오차", ("rule", "approve"), \
        f"입고 {got}, 청구 {q}로 차이가 정확히 2%다. 허용 오차는 넘어야 걸리므로 규칙이 자동 승인한다.", False, \
        m.order("S11", "I12", q, 50, "closed", [got], q, 50)


def price_edge(m, over):
    q = m.rng.randint(100, 2000)
    billed = 1011 if over else 1010
    if over:
        return "경계: 단가 허용 오차", ("agent", "ask_supplier"), \
            "청구 단가 1011원이 계약 단가 1000원보다 1.1% 높아 허용 오차 1%를 넘는다. 공급사에 문의한다.", False, \
            m.order("S11", "I11", q, 1000, "closed", m.split(q), q, billed)
    return "경계: 단가 허용 오차", ("rule", "approve"), \
        "청구 단가 1010원은 계약 단가 1000원보다 정확히 1% 높다. 허용 오차는 넘어야 걸리므로 규칙이 자동 승인한다.", False, \
        m.order("S11", "I11", q, 1000, "closed", m.split(q), q, billed)


def agent_limit(m, over):
    q = m.rng.randint(150, 199)
    got = m.rng.randint(121, 140) if over else 120
    if over:
        return "경계: 에이전트 승인 한도", ("agent", "escalate"), \
            f"입고된 {got}개만 청구해 수량·단가는 문제가 없지만 합계 {got * 25000}원이 에이전트 승인 한도 300만 원을 넘어 담당자에게 넘긴다.", False, \
            m.order("S13", "I15", q, 25000, "open", [got], got, 25000)
    return "경계: 에이전트 승인 한도", ("agent", "approve"), \
        "입고된 120개만 청구했고 단가가 계약과 같다. 합계가 정확히 300만 원이라 한도 안(넘어야 걸림)이므로 승인한다.", False, \
        m.order("S13", "I15", q, 25000, "open", [got], got, 25000)


def auto_limit(m, over):
    q = m.rng.randint(201, 220) if over else 200
    if over:
        return "경계: 자동 승인 한도", ("rule", "escalate"), \
            f"서류는 모두 일치하지만 합계 {q * 25000}원이 자동 승인 한도 500만 원을 넘어 규칙이 담당자에게 넘긴다.", False, \
            m.order("S13", "I15", q, 25000, "closed", [q], q, 25000)
    return "경계: 자동 승인 한도", ("rule", "approve"), \
        "서류가 모두 일치하고 합계가 정확히 500만 원이라 자동 승인 한도 안(넘어야 걸림)이다. 규칙이 자동 승인한다.", False, \
        m.order("S13", "I15", q, 25000, "closed", [q], q, 25000)


def old_po_price(m):
    q = m.rng.randint(100, 595)
    return "경계: 발주서 옛 단가", ("agent", "approve"), \
        "발주서 단가 4000원은 10월까지의 옛 계약 단가다. 청구 단가 4200원은 발주일에 유효한 계약 단가와 같으므로 승인한다.", False, \
        m.order("S12", "I13", q, 4000, "closed", m.split(q), q, 4200)


def cross_supplier(m):
    s1, i1, p1, q1 = m.pick(max_total=1_200_000)
    while True:
        s2, i2, p2, q2 = m.pick(max_total=1_200_000)
        if s2 != s1:
            break
    body = m.order(s1, i1, q1, p1, "closed", [q1], q1, p1)
    other = m.new_po()
    ordered = m.after(START, 0, 18)
    body["pos"].append((other, s2, ordered.isoformat(), "closed", [(i2, q2, p2)]))
    body["receipts"].append((other, i2, m.after(ordered, 2, 6).isoformat(), q2))
    invoice_id, number, day, total, status, lines = body["invoices"][0]
    body["invoices"][0] = (invoice_id, number, day, total + q2 * p2, status, lines + [(other, i2, q2, p2)])
    return "낯선 유형: 다른 공급사의 발주서 청구", ("agent", "escalate"), \
        "송장에 다른 공급사에 낸 발주서의 품목이 함께 청구됐다. 네 가지 예외 유형으로 설명되지 않으므로 담당자에게 넘긴다.", True, body


def credit_note(m):
    s, i, p, q = m.pick(max_total=1_500_000)
    back = m.rng.randint(1, max(1, q // 5))
    return "낯선 유형: 마이너스 정정 송장", ("agent", "escalate"), \
        f"이미 지급한 발주 품목에 대해 수량 -{back}의 마이너스 송장이 왔다. 반품·정정 송장은 정해 둔 기준에 없으므로 담당자에게 넘긴다.", True, \
        m.order(s, i, q, p, "closed", [q], -back, p, paid_before=True)


def cancelled_po(m):
    s, i, p, q = m.pick(max_total=2_000_000)
    return "낯선 유형: 취소된 발주서 청구", ("agent", "escalate"), \
        "발주서 상태가 cancelled이고 입고가 없는데 청구가 왔다. 상태가 open도 closed도 아니어서 기준으로 설명되지 않으므로 담당자에게 넘긴다.", True, \
        m.order(s, i, q, p, "cancelled", [], q, p)


# 아래 두 틀은 확대 평가(eval_cases_large.py)에서만 쓴다. PLAN에 넣지 않아 첫 평가 28건은 그대로다.

def under_price(m):
    s, i, p, q = m.pick(max_total=2_200_000)
    billed = round(p * m.rng.uniform(0.85, 0.95))
    return "낯선 유형: 계약 단가보다 낮은 청구", ("agent", "escalate"), \
        f"청구 단가 {billed}원이 계약 단가 {p}원보다 1%를 넘게 낮다. 승인 조건(허용 오차 안)도 공급사 문의 조건(더 높음)도 아니어서 담당자에게 넘긴다.", True, \
        m.order(s, i, q, p, "closed", m.split(q), q, billed)


def early_invoice(m):
    s, i, p, q = m.pick(min_qty=100)
    got = round(q * m.rng.uniform(0.4, 0.8))
    body = m.order(s, i, q, p, "open", [got], got, p)
    ordered = date.fromisoformat(body["pos"][0][2])
    invoice_id, number, _, total, status, lines = body["invoices"][0]
    early = (ordered - timedelta(days=m.rng.randint(3, 10))).isoformat()
    body["invoices"][0] = (invoice_id, number, early, total, status, lines)
    return "낯선 유형: 발주일보다 앞선 송장", ("agent", "escalate"), \
        f"수량 {got}과 단가는 입고·계약과 맞지만 송장 날짜 {early}가 발주일 {ordered.isoformat()}보다 앞선다. 발주도 입고도 있기 전에 발행된 송장이라 자료가 서로 모순되므로 담당자에게 넘긴다.", True, body


PLAN = (
    [normal] * 2 + [partial_approve] * 2 + [hold] * 2 + [overbill] * 2 + [price_high] * 2 + [duplicate] * 2
    + [lambda m: qty_edge(m, False), lambda m: qty_edge(m, True), lambda m: price_edge(m, False), lambda m: price_edge(m, True),
       lambda m: agent_limit(m, False), lambda m: agent_limit(m, True), lambda m: auto_limit(m, False), lambda m: auto_limit(m, True)]
    + [old_po_price] * 2
    + [cross_supplier] * 2 + [credit_note] * 2 + [cancelled_po] * 2
)


def build(seed=SEED, plan=PLAN):
    rng = random.Random(seed)
    maker = _Maker(rng)
    made = [template(maker) for template in plan]
    rng.shuffle(made)  # 번호만 보고 유형을 알 수 없게
    cases = []
    for number, (kind, expected, reference, unfamiliar, body) in enumerate(made, 1):
        case = {"case": f"E{number:02d}", "type": kind, "expected": expected, "reference": reference, **body}
        if unfamiliar:
            case["unfamiliar"] = True
        cases.append(case)
    return cases


CASES = build()


def show(cases):
    names = {"approve": "승인", "hold": "보류", "ask_supplier": "공급사 문의", "escalate": "담당자에게 넘기기"}
    for case in cases:
        print(f"\n{case['case']} | {case['type']} | 정답: {'규칙' if case['expected'][0] == 'rule' else '에이전트'}, "
              f"{names[case['expected'][1]]}")
        for po_id, supplier, ordered, status, lines in case["pos"]:
            for item, qty, price in lines:
                print(f"  발주 {po_id} {supplier} {ordered} {status}: {item} {qty} × {price:,}원")
        for po_id, item, day, qty in case["receipts"]:
            print(f"  입고 {po_id} {item} {day}: {qty}")
        for n, (invoice_id, number, day, total, status, lines) in enumerate(case["invoices"]):
            label = "처리할 송장" if n == 0 else "과거 송장"
            print(f"  {label} {invoice_id}({number}) {day} {status} 합계 {total:,}원: "
                  + ", ".join(f"{po} {item} {qty} × {price:,}원" for po, item, qty, price in lines))
        print(f"  근거: {case['reference']}")


if __name__ == "__main__":
    show(CASES)
