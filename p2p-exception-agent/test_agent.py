"""에이전트 호출 루프 점검. 실행(이 폴더에서): .venv/bin/python test_agent.py

기본은 가짜 모델로 루프만 확인한다(API를 부르지 않는다).
--live를 붙이면 임시 DB의 송장 한 건으로 실제 모델을 한 번 불러 본다(과금됨).
"""
import json
import sqlite3
import sys
from types import SimpleNamespace as NS

import agent
import tools
from testdb import temp_db


def use(name, **arguments):
    return NS(type="tool_use", id=f"id-{name}", name=name, input=arguments)


def reply(*blocks, stop_reason="tool_use"):
    return NS(stop_reason=stop_reason, content=list(blocks))


class FakeClient:
    """정해 둔 응답을 차례로 돌려준다. 다 쓰면 마지막 응답을 반복한다."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.messages = self

    def create(self, **request):
        self.last_request = request
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


APPROVE = use("submit_decision", decision="approve", reason="일치", supplier_message="")

with temp_db():
    if "--live" in sys.argv:
        result = agent.investigate("INV1")
        assert result["decision"] in agent.DECISIONS
        print(json.dumps(result, ensure_ascii=False, indent=2))
        sys.exit()

    # 조회 두 번 뒤 결정: 조회 기록이 남고 decisions에 저장된다
    client = FakeClient(reply(use("get_purchase_order", po_id="PO1"), use("get_receipts", po_id="PO1")), reply(APPROVE))
    result = agent.investigate("INV1", settings={"qty_tolerance": 0}, client=client)
    assert result["decision"] == "approve"
    assert [call["tool"] for call in result["tool_calls"]] == ["get_purchase_order", "get_receipts"]
    assert "회사 기준" in client.last_request["messages"][0]["content"]
    agent.record("INV1", result)
    with sqlite3.connect(tools.DB_PATH) as db:
        row = db.execute("SELECT decided_by, decision, tool_calls FROM decisions").fetchone()
    assert row[:2] == ("agent", "approve") and len(json.loads(row[2])) == 2

    # 조회와 같은 차례에 낸 결정은 받지 않는다
    client = FakeClient(reply(use("get_receipts", po_id="PO1"), APPROVE), reply(use("submit_decision", decision="hold", reason="r", supplier_message="")))
    assert agent.investigate("INV1", client=client)["decision"] == "hold"

    # 도구 오류는 프로그램을 멈추지 않고 모델에게 돌아간다
    client = FakeClient(reply(use("get_purchase_order", po_id="없음"), use("없는도구")), reply(APPROVE))
    assert [call["is_error"] for call in agent.investigate("INV1", client=client)["tool_calls"]] == [True, True]

    # 결정을 내지 않거나 응답이 중단되면 담당자에게 넘긴다
    assert agent.investigate("INV1", client=FakeClient(reply(NS(type="text", text="승인"), stop_reason="end_turn")))["decision"] == "escalate"
    assert agent.investigate("INV1", client=FakeClient(reply(stop_reason="refusal")))["decision"] == "escalate"

print("ok")
