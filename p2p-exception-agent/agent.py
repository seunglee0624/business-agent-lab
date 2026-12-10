"""예외 송장을 조사하는 에이전트.

모델이 조회 도구를 골라 부르고, 마지막에 submit_decision으로 결정을 제출한다.
프로그램은 도구를 실행하고 결과를 돌려주는 일을 반복한다. 실행은 run.py로 한다.
"""
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import anthropic
from dotenv import load_dotenv

import tools

HERE = Path(__file__).resolve().parent
load_dotenv(HERE / ".env")

MODEL = "claude-haiku-5-5"
MAX_ROUNDS = 8  # 모델을 부르는 횟수의 상한. 넘으면 담당자에게 넘긴다.
DECISIONS = ["approve", "hold", "ask_supplier", "escalate"]

# 최종 결정은 이 도구로만 받는다. strict라서 decision은 enum 밖의 값이 될 수 없다.
SUBMIT_DECISION = {
    "name": "submit_decision",
    "description": (
        "조사를 마친 뒤 최종 결정을 제출한다. 조회 도구와 같은 차례에 부르지 말고, "
        "조회 결과를 모두 확인한 다음 이 도구만 따로 부른다."
    ),
    "strict": True,
    "input_schema": {
        "type": "object",
        "properties": {
            "decision": {
                "type": "string",
                "enum": DECISIONS,
                "description": (
                    "approve: 지급 승인. hold: 보류. ask_supplier: 공급사에 문의. "
                    "escalate: 담당자에게 넘기기."
                ),
            },
            "reason": {
                "type": "string",
                "description": "판단 근거. 어떤 자료의 어떤 값을 보고 이렇게 결정했는지 적는다.",
            },
            "supplier_message": {
                "type": "string",
                "description": "decision이 ask_supplier일 때 공급사에 보낼 문의 초안. 그 외에는 빈 문자열.",
            },
        },
        "required": ["decision", "reason", "supplier_message"],
        "additionalProperties": False,
    },
}

TOOLS = tools.TOOLS + [SUBMIT_DECISION]

SYSTEM_PROMPT = """당신은 중소 제조업체 구매팀의 송장 조사 담당입니다.
발주서·입고·송장이 일치하지 않아 자동 승인되지 못한 송장 한 건을 받아, 원인을 조사하고 처리 방법을 결정합니다.

받는 것
- 처리할 송장, 규칙 검사가 찾은 불일치 내역, 회사 기준(허용 오차와 승인 한도).
- 불일치 내역의 차이(%)는 프로그램이 계산한 값입니다. 다시 계산하지 말고 그대로 쓰세요.
- 허용 오차와 한도는 회사 기준에 주어진 값만 씁니다. 스스로 정하지 마세요.

조사 방법
- 데이터는 조회 도구로만 볼 수 있습니다. 이 송장과 관련된 서류만 조회하세요.
- 무엇을 조회할지는 스스로 정합니다. 불일치의 원인을 설명하는 데 필요한 자료를 봅니다: 발주서(상태 포함), 입고 이력, 계약 단가, 같은 공급사의 과거 송장.
- 조회한 값을 근거로 판단합니다. 조회하지 않은 사실을 추측해서 근거로 쓰지 마세요.

회사 정책
- 기준 단가는 발주일에 유효한 계약 단가입니다. 계약 단가가 없는 품목은 발주 단가가 기준입니다.
- 발주서 상태 open은 입고가 더 올 수 있다는 뜻이고, closed는 입고가 끝났다는 뜻입니다.
- 중복 청구 의심: 같은 공급사가 같은 송장 번호를 다시 보냈거나, 같은 발주 품목의 누적 청구 수량이 입고 합계를 넘는 경우.
- 발주 수량까지만 지급 대상입니다.

결정 기준
- approve: 차이가 조회한 자료로 설명되고(예: 입고된 만큼만 청구함, 청구 단가가 기준 단가와 일치함), 청구 수량이 입고 합계를 허용 오차 넘게 초과하지 않고, 청구 단가가 기준 단가의 허용 오차 안이며, 송장 합계가 에이전트 승인 한도 이하일 때.
- hold: 우리 쪽에서 기다리면 해결되는 경우. 청구 수량이 입고 합계보다 많고, 발주서가 open이어서 그 모자란 수량의 입고를 기다리는 중일 때. 청구 수량이 입고 합계 이하이면 기다릴 것이 없으므로 hold가 아닙니다. 발주 수량 중 아직 청구되지 않은 잔량은 이 송장과 상관없습니다.
- ask_supplier: 공급사 서류가 틀린 것으로 보이는 경우. 청구 단가가 기준 단가보다 허용 오차 넘게 높음, 발주서가 closed인데 청구 수량이 입고 합계보다 허용 오차 넘게 많음, 중복 청구 의심. supplier_message에 공급사에 보낼 문의 초안을 씁니다.
- escalate: 위 경우로 설명되지 않는 낯선 유형, 다른 문제가 없어 승인하려 해도 송장 합계가 에이전트 승인 한도를 넘는 경우, 발주 수량을 넘는 청구, 자료끼리 모순되어 확신할 수 없는 경우. 억지로 판단하지 마세요.

조사를 마치면 submit_decision 도구로 결정 하나를 제출합니다. 글로만 답하고 끝내면 안 됩니다.
reason에는 어떤 자료의 어떤 값을 비교했는지 숫자와 함께 적습니다."""


def run_tool(name, arguments):
    """조회 도구 하나를 실행한다. (결과 글, 오류 여부)를 돌려준다."""
    function = tools.FUNCTIONS.get(name)
    if function is None:
        return f"unknown tool: {name}", True
    try:
        return json.dumps(function(**arguments), ensure_ascii=False), False
    except (ValueError, TypeError, sqlite3.Error) as error:  # 없는 번호, 잘못된 인자(목록 같은 것 포함): 모델이 보고 고칠 수 있게 돌려준다
        return f"error: {error}", True


def investigate(invoice_id, settings=None, findings=None, client=None):
    """송장 한 건을 조사해 {decision, reason, supplier_message, tool_calls}를 돌려준다."""
    client = client or anthropic.Anthropic()
    content = "처리할 송장:\n" + json.dumps(tools.get_invoice(invoice_id), ensure_ascii=False, indent=2)
    if findings:
        content += "\n\n규칙 검사가 찾은 불일치 내역:\n" + "\n".join(f"- {finding}" for finding in findings)
    if settings:
        content += "\n\n회사 기준:\n" + json.dumps(settings, ensure_ascii=False, indent=2)
    messages = [{"role": "user", "content": content}]
    calls = []

    def give_up(why):
        # 고정 원칙 4: 결정을 내지 못하면 담당자에게 넘긴다.
        return {"decision": "escalate", "reason": f"에이전트가 결정을 내지 못했습니다: {why}",
                "supplier_message": "", "tool_calls": calls}

    for _ in range(MAX_ROUNDS):
        response = client.messages.create(
            model=MODEL,
            max_tokens=16000,
            system=SYSTEM_PROMPT,
            tools=TOOLS,
            output_config={"effort": "medium"},
            messages=messages,
        )
        if response.stop_reason in ("refusal", "max_tokens"):
            return give_up(f"모델 응답이 중단됨({response.stop_reason})")
        messages.append({"role": "assistant", "content": response.content})
        uses = [block for block in response.content if block.type == "tool_use"]
        if not uses:
            messages.append({"role": "user", "content": "submit_decision 도구로 결정을 제출하세요."})
            continue

        looked_up = any(block.name != "submit_decision" for block in uses)
        results = []
        for block in uses:
            if block.name == "submit_decision":
                if not looked_up:
                    return {**block.input, "tool_calls": calls}
                # 조회와 같은 차례에 낸 결정은 그 조회 결과를 보지 않고 낸 것이라 받지 않는다.
                text, is_error = "조회 결과를 확인한 뒤 submit_decision만 따로 호출하세요.", True
            else:
                text, is_error = run_tool(block.name, block.input)
                calls.append({"tool": block.name, "input": block.input, "result": text, "is_error": is_error})
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": text, "is_error": is_error})
        messages.append({"role": "user", "content": results})

    return give_up(f"모델 호출 {MAX_ROUNDS}회 안에 결정을 제출하지 않음")


def record(invoice_id, result, decided_by="agent"):
    """결정과 조회 기록을 decisions 테이블에 남긴다."""
    with closing(sqlite3.connect(tools.DB_PATH)) as db, db:
        db.execute(
            "INSERT INTO decisions (invoice_id, decided_by, decision, reason, supplier_message, tool_calls)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (invoice_id, decided_by, result["decision"], result["reason"], result["supplier_message"],
             json.dumps(result["tool_calls"], ensure_ascii=False)),
        )
