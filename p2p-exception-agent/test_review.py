"""검토 에이전트 점검. 모델을 부르지 않는다. 실행: .venv/bin/python test_review.py"""
import sqlite3
from types import SimpleNamespace as NS

import anthropic

import review
import tools
from testdb import temp_db

ITEM = {"invoice": {"id": "INV1"}, "findings": ["차이"], "settings": {"price_tolerance_pct": 1}, "reason": "근거",
        "tool_calls": [{"tool": "get_receipts", "input": {"po_id": "PO1"}, "result": "[]", "is_error": False}]}


def client(*replies):
    queue = iter(replies)

    def create(**request):
        reply = next(queue)
        if isinstance(reply, Exception):
            raise reply
        return reply
    return NS(messages=NS(create=create))


def submit(verdict):
    return NS(stop_reason="tool_use", content=[NS(type="tool_use", name="submit_review", input={"verdict": verdict, "reason": "맞대 봄"})])


text = NS(stop_reason="end_turn", content=[NS(type="text", text="통과")])
assert "get_receipts" in review.material(ITEM) and "근거" in review.material(ITEM)
assert review.check(ITEM, client(submit("pass"))) == {"verdict": "pass", "reason": "맞대 봄"}
assert review.check(ITEM, client(text, submit("escalate")))["verdict"] == "escalate"      # 글로만 답하면 한 번 더 요청한다
for broken in (client(text, text), client(NS(stop_reason="refusal", content=[])),
               client(anthropic.APIConnectionError(request=None))):         # 결과를 못 받으면 넘긴다
    result = review.check(ITEM, broken)
    assert result["verdict"] == "escalate" and result["error"], result

with temp_db():
    settings = {"price_tolerance_pct": 1}
    assert review.price_problems("INV1", settings) == []                                    # 청구 110원, 발주일의 계약 단가 110원
    with sqlite3.connect(tools.DB_PATH) as db:
        db.execute("UPDATE invoice_lines SET unit_price = 112 WHERE id = 1")
    assert len(review.price_problems("INV1", settings)) == 1                                # 한 줄만 1%를 넘는다
    assert len(review.code_problems("INV1", {"price_tolerance_pct": 5, "qty_tolerance_pct": 2, "total_tolerance_won": 10})) == 3  # PO2 누적 청구 100: 입고 0과 발주 50을 넘음, 합계 어긋남
    for verdict, decision in (("pass", "approve"), ("escalate", "escalate")):
        review.after_approve("INV1", settings, [], {"reason": "근거", "tool_calls": []}, client(submit(verdict)))
        row = tools._rows("SELECT decided_by, decision, reason FROM decisions ORDER BY id DESC LIMIT 1")[0]
        assert row["decided_by"] == "agent" and row["decision"] == decision and row["reason"].startswith(review.MARK), row
print("ok")
