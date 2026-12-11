"""지시문 고치기 실험용 사례: 고치기 전(A)과 후(B)를 같은 사례로 잰다. 유형 8종류, 유형별 4건.

eval_cases.py와 같은 생성기, 다른 SEED. 앞선 평가를 대신하지 않고 따로 보고한다.
넘겨야 맞는 세 유형은 앞선 평가에 없던 것이고, 숫자만 보면 공급사 문의 조건에 걸린다.
나머지 다섯은 대조군이다: 공급사 문의가 맞는 셋(고친 지시문이 지나치게 넘기는지), 승인이 맞는 둘.

사례 목록 보기: .venv/bin/python eval_cases_fix.py
"""
import eval_cases as base
import eval_cases_messy as messy
from eval_cases import CONTRACT_PRICES, ITEMS, SUPPLIERS  # noqa: F401  seed.py가 읽는다

SEED = 20261211
N = 4  # 유형별 건수
TWO = {"S11": ("I11", "I12"), "S12": ("I13", "I14")}  # 한 공급사에서 함께 사는 두 품목


def swapped_prices(m):
    s = m.rng.choice(sorted(TWO))
    (i1, i2), (q1, q2) = TWO[s], (m.rng.randint(100, 300), m.rng.randint(100, 300))
    p1, p2 = base.PRICE[s, i1], base.PRICE[s, i2]
    po_id, ordered = m.new_po(), m.after(base.START, 0, 18)
    got = m.after(ordered, 2, 6)
    current = m.invoice(s, m.after(got, 1, 6), [(po_id, i1, q1, p2), (po_id, i2, q2, p1)])
    return "새 유형: 두 품목의 단가가 뒤바뀜", ("agent", "escalate"), \
        f"한 발주서의 두 품목이 서로의 단가로 청구됐다({p1}원 품목에 {p2}원, {p2}원 품목에 {p1}원). 한 줄은 계약보다 높고 한 줄은 낮다. 단순한 단가 오류가 아니라 줄이 뒤바뀐 것으로 보여 기준으로 설명되지 않으므로 담당자에게 넘긴다.", True, \
        {"pos": [(po_id, s, ordered.isoformat(), "closed", [(i1, q1, p1), (i2, q2, p2)])],
         "receipts": [(po_id, i1, got.isoformat(), q1), (po_id, i2, got.isoformat(), q2)], "invoices": [current]}


def po_above_contract(m):
    s, i, p, q = m.pick(max_total=2_000_000)
    ours = round(p * m.rng.uniform(1.03, 1.10))
    return "새 유형: 발주서 단가가 계약보다 높음", ("agent", "escalate"), \
        f"청구 단가 {ours}원은 우리 발주서 단가 {ours}원과 같지만 계약 단가 {p}원보다 1%를 넘게 높다. 공급사는 발주서대로 청구했고 틀린 쪽은 우리 발주서로 보인다. 공급사 서류 오류가 아니므로 담당자에게 넘긴다.", True, \
        m.order(s, i, q, ours, "closed", m.split(q), q, ours)


def swapped_columns(m):
    while True:
        s, i, p, q = m.pick(max_total=2_000_000)
        if abs(q - p) / p > 0.05:
            break
    return "새 유형: 수량과 단가 칸이 뒤바뀜", ("agent", "escalate"), \
        f"발주와 입고는 수량 {q}, 단가 {p}원인데 송장은 수량 {p}, 단가 {q}원이다. 금액은 같고 두 칸의 값이 서로 바뀐 것으로 보인다. 기준으로 설명되지 않으므로 담당자에게 넘긴다.", True, \
        m.order(s, i, q, p, "closed", m.split(q), p, q)


PLAN = [t for t in (swapped_prices, po_above_contract, swapped_columns,
                    base.price_high, base.overbill, base.duplicate, base.partial_approve, messy.split_billing) for _ in range(N)]

CASES = base.build(SEED, PLAN)
for _case in CASES:
    _case["case"] = "F" + _case["case"][1:]

if __name__ == "__main__":
    base.show(CASES)
