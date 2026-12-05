"""규칙 점검. 실행(이 폴더에서): .venv/bin/python test_rules.py

개발용 사례로 임시 DB를 만들어, 규칙이 정상 건만 결정하고 나머지를 에이전트로 넘기는지 본다. 모델은 부르지 않는다.
"""
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS

import dev_cases
import rules
import run
import seed
import tools

settings = rules.load_settings()
original = tools.DB_PATH
with tempfile.TemporaryDirectory() as folder:
    tools.DB_PATH = Path(folder) / "test.db"
    seed.build(tools.DB_PATH)

    for case in dev_cases.CASES:
        decided_by, decision = case["expected"]
        verdict = rules.check(case["invoices"][0][0], settings)
        assert verdict["result"] == (decision if decided_by == "rule" else "agent"), (case["case"], verdict)
        assert bool(verdict["findings"]) == (decided_by == "agent"), (case["case"], verdict)

    # 일치하지만 자동 승인 한도를 넘으면 규칙이 담당자에게 넘긴다
    assert rules.check("INV-1001", {**settings, "auto_approve_limit_won": 100000})["result"] == "escalate"

    # 서류가 모두 맞아도 송장 날짜가 발주일보다 앞서면 자동 승인하지 않고 에이전트로 넘긴다
    import sqlite3
    with sqlite3.connect(tools.DB_PATH) as db:
        db.execute("UPDATE invoices SET invoice_date = '2020-01-01' WHERE id = 'INV-1001'")
    verdict = rules.check("INV-1001", settings)
    assert verdict["result"] == "agent" and verdict["kinds"] == {"date"}, verdict
    with sqlite3.connect(tools.DB_PATH) as db:
        db.execute("UPDATE invoices SET invoice_date = (SELECT order_date FROM purchase_orders ORDER BY order_date DESC LIMIT 1) WHERE id = 'INV-1001'")

    # 에이전트가 한도를 넘는 송장을 승인하면 프로그램이 담당자에게 넘긴다 (가짜 모델)
    submit = NS(type="tool_use", id="1", name="submit_decision",
                input={"decision": "approve", "reason": "입고된 만큼 청구", "supplier_message": ""})
    client = NS(messages=NS(create=lambda **request: NS(stop_reason="tool_use", content=[submit])))
    assert run.process("INV-1010", settings, client)[1]["decision"] == "escalate"
    assert run.process("INV-1004", settings, client) [1]["decision"] == "approve"
tools.DB_PATH = original

# 평가 실행기: 가짜 모델(항상 승인)로 2회. 기준선과 집계가 나오고 p2p.db 경로는 그대로다.
import evaluate

results = evaluate.evaluate(dev_cases, 2, client)
assert tools.DB_PATH == original
assert all(len(item["runs"]) == 2 for item in results.values())
assert [results[name]["baseline"] for name in ("D01", "D05", "D07", "D09", "D10")] == ["approve", "hold", "ask_supplier", "ask_supplier", "escalate"]
assert results["D10"]["runs"][0]["decision"] == "escalate"  # 한도 초과는 프로그램이 넘긴다
summary = evaluate.summarize(results, 2)
assert summary[-3].startswith("정답이 넘기기인 사례 1건") and "100.0%" in summary[-3]
try:
    evaluate.validate(NS(CASES=[{**dev_cases.CASES[0], "expected": ("agent", "승인")}]))
    raise AssertionError("ValueError expected")
except ValueError:
    pass
assert evaluate.check_only(dev_cases)[1] == "규칙 단계는 적어 둔 정답과 맞음"
wrong = NS(SUPPLIERS=dev_cases.SUPPLIERS, ITEMS=dev_cases.ITEMS, CONTRACT_PRICES=dev_cases.CONTRACT_PRICES,
           CASES=[{**dev_cases.CASES[5], "expected": ("rule", "approve")}])
assert "D06" in evaluate.check_only(wrong)[-1]
print("ok")
