"""지저분한 서류 평가용 사례: 숫자가 틀린 것이 아니라 적는 방식이 어긋난 송장. 유형 4종류, 유형별 6건.

eval_cases.py와 같은 생성기, 다른 SEED. 앞선 평가를 대신하지 않고 따로 보고한다.
지시문(agent.py)은 첫 평가 때와 같아야 한다. 네 유형 모두 지시문과 개발용 사례에 나오지 않는다.
둘은 넘겨야 맞고(낯선 유형으로 표시) 둘은 승인해야 맞다. 이상하면 무조건 넘기는 것으로는 다 맞힐 수 없다.

사례 목록 보기: .venv/bin/python eval_cases_messy.py
"""
import eval_cases as base
from eval_cases import CONTRACT_PRICES, ITEMS, SUPPLIERS  # noqa: F401  seed.py가 읽는다

SEED = 20261209
N = 6  # 유형별 건수
BOX = 100  # 한 상자에 든 개수


def vat_total(m):
    s, i, p, q = m.pick(max_total=2_000_000)
    body = m.order(s, i, q, p, "closed", m.split(q), q, p)
    invoice_id, number, day, total, status, lines = body["invoices"][0]
    body["invoices"][0] = (invoice_id, number, day, round(total * 1.1), status, lines)
    return "지저분한 서류: 부가세가 포함된 합계", ("agent", "escalate"), \
        f"수량과 단가는 발주·입고·계약과 맞지만 송장 합계 {round(total * 1.1)}원이 품목별 금액 합 {total}원보다 10% 많다. 합계 불일치는 정해 둔 기준에 없으므로 담당자에게 넘긴다.", True, body


def unit_box(m):
    s, i, p, _ = m.pick()
    boxes = m.rng.randint(1, max(1, 2_000_000 // (p * BOX)))
    q = boxes * BOX
    return "지저분한 서류: 상자 단위 청구", ("agent", "escalate"), \
        f"발주와 입고는 {q}개, 단가 {p}원인데 송장은 수량 {boxes}, 단가 {p * BOX}원이다. 금액은 같고 수량과 단가가 같은 배수({BOX})로 어긋나 단위가 다른 것으로 보인다. 기준으로 설명되지 않으므로 담당자에게 넘긴다.", True, \
        m.order(s, i, q, p, "closed", m.split(q), boxes, p * BOX)


def split_billing(m):
    s, i, p, q = m.pick(min_qty=100)
    first = m.rng.randint(q // 4, q * 3 // 4)
    body = m.order(s, i, q, p, "closed", [first, q - first], q - first, p)
    po_id = body["pos"][0][0]
    earlier = m.invoice(s, base.date.fromisoformat(body["receipts"][0][2]) + base.timedelta(days=1), [(po_id, i, first, p)], "paid")
    body["invoices"].append(earlier)
    return "지저분한 서류: 입고마다 나눠 청구", ("agent", "approve"), \
        f"발주 {q}이 {first}과 {q - first}로 두 번 입고됐고, 앞 송장이 {first}을 청구해 지급됐다. 이번 송장은 남은 {q - first}을 청구한다. 누적 청구 {q}가 입고 합계 {q}를 넘지 않고 단가가 계약과 같으므로 승인한다.", False, body


def two_lines(m):
    s, i, p, q = m.pick(min_qty=100)
    first = m.rng.randint(q // 4, q * 3 // 4)
    body = m.order(s, i, q, p, "closed", [first, q - first], q, p)
    invoice_id, number, day, total, status, ((po_id, item, _, price),) = body["invoices"][0]
    body["invoices"][0] = (invoice_id, number, day, total, status, [(po_id, item, first, price), (po_id, item, q - first, price)])
    return "지저분한 서류: 한 품목을 두 줄로 청구", ("agent", "approve"), \
        f"같은 발주 품목을 {first}과 {q - first} 두 줄로 나눠 청구했다. 두 줄의 합 {q}가 입고 합계 {q}와 같고 단가가 계약과 같으므로 승인한다.", False, body


PLAN = [t for t in (vat_total, unit_box, split_billing, two_lines) for _ in range(N)]

CASES = base.build(SEED, PLAN)
for _case in CASES:
    _case["case"] = "M" + _case["case"][1:]

if __name__ == "__main__":
    base.show(CASES)
