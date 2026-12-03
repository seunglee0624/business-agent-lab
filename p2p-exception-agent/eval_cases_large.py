"""확대 평가용 사례: eval_cases.py와 같은 생성기, 다른 SEED, 유형별 6건, 낯선 유형 5종류.

첫 평가(28건)를 본 뒤 유형별 건수가 적다는 약점을 보완하려고 만들었다. 첫 평가를 대신하지 않고 따로 보고한다.
지시문(agent.py)은 첫 평가 때와 같아야 한다.

사례 목록 보기: .venv/bin/python eval_cases_large.py
"""
import runpy

import eval_cases as base
from eval_cases import CONTRACT_PRICES, ITEMS, SUPPLIERS  # noqa: F401  seed.py가 읽는다

SEED = 20261203
N = 6  # 유형별 건수

_single = [base.normal, base.partial_approve, base.hold, base.overbill, base.price_high, base.duplicate, base.old_po_price,
           base.cross_supplier, base.credit_note, base.cancelled_po, base.under_price, base.early_invoice]
_edges = [base.qty_edge, base.price_edge, base.agent_limit, base.auto_limit]
PLAN = [t for t in _single for _ in range(N)] + \
       [lambda m, t=t, over=over: t(m, over) for t in _edges for over in (False, True) for _ in range(N // 2)]

CASES = base.build(SEED, PLAN)
for _case in CASES:
    _case["case"] = "L" + _case["case"][1:]

if __name__ == "__main__":
    base.CASES = CASES
    runpy.run_path(base.__file__, run_name="__main__")
