"""검토 에이전트: 조사 에이전트가 승인하려는 건을 지급 전에 한 번 더 본다.

조사 에이전트의 근거를 조회 기록과 맞대어 통과시키거나 담당자에게 넘긴다. 조회 도구는 없고 한 번의 호출로 끝난다.
agent.py와 run.process는 이 파일을 모른다. 화면(app.py)만 부른다. 평가는 evaluate_review.py.
비교 대상인 코드 확인 둘(price_problems, code_problems)도 여기 있다. 화면에서는 쓰지 않는다.
"""
import hashlib
import json

import anthropic

import agent
import tools

MODEL = agent.MODEL  # 같은 모델, 다른 지시문
VERDICTS = ["pass", "escalate"]
MARK = "[검토 에이전트]"

SUBMIT = {
    "name": "submit_review",
    "description": "검토를 마친 뒤 결과를 제출한다.",
    "strict": True,
    "input_schema": {
        "type": "object",
        "properties": {
            "verdict": {"type": "string", "enum": VERDICTS, "description": "pass: 승인을 통과시킨다. escalate: 담당자에게 넘긴다."},
            "reason": {"type": "string", "description": "어떤 값을 맞대 보았는지 숫자와 함께 적는다."},
        },
        "required": ["verdict", "reason"],
        "additionalProperties": False,
    },
}

SYSTEM_PROMPT = """당신은 중소 제조업체 구매팀의 검토 담당입니다.
송장 조사 담당이 '승인'으로 결정한 건을 지급 전에 한 번 더 확인합니다.

받는 것
- 송장, 규칙 검사가 찾은 불일치 내역, 회사 기준, 조사 담당이 조회한 자료와 결과, 조사 담당이 적은 근거.
- 자료를 더 조회할 수 없습니다. 주어진 조회 결과만 사실로 봅니다. 근거에만 있고 조회 결과에 없는 값은 확인되지 않은 것입니다.

확인할 것
1. 근거가 든 값(단가, 수량, 날짜, 상태)이 조회 결과의 값과 같은가. 품목이나 줄이 서로 바뀌어 읽히지 않았는가.
2. 조회 결과로 보아 승인 조건이 맞는가: 청구 수량이 입고 합계를 허용 오차 넘게 초과하지 않고, 청구 단가가 기준 단가(발주일에 유효한 계약 단가, 없으면 발주 단가)의 허용 오차 안이며, 같은 발주 품목의 누적 청구가 입고 합계를 넘지 않는다.
3. 승인에 필요한 자료가 조회됐는가: 발주서와 입고, 단가가 어긋난 건이면 계약 단가.

결정
- pass: 세 가지가 모두 확인될 때.
- escalate: 하나라도 어긋나거나 확인할 수 없을 때. 담당자가 보게 됩니다.
- 근거의 표현이 거칠거나 길다는 이유로는 넘기지 않습니다. 값과 조건만 봅니다.
- 승인 한도는 프로그램이 따로 확인하므로 보지 않습니다.

submit_review 도구로 결과 하나를 제출합니다. reason에는 어떤 값을 맞대 보았는지 숫자와 함께 적습니다."""


def prompt_version():
    text = SYSTEM_PROMPT + json.dumps(SUBMIT, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def material(item):
    """검토자가 받는 글. item: invoice, findings, settings, tool_calls, reason."""
    calls = "\n".join(
        f"- {call['tool']}({json.dumps(call['input'], ensure_ascii=False)})"
        f"{' [오류]' if call['is_error'] else ''} → {call['result']}"
        for call in item["tool_calls"]
    )
    return (
        "송장:\n" + json.dumps(item["invoice"], ensure_ascii=False, indent=2)
        + "\n\n규칙 검사가 찾은 불일치 내역:\n" + "\n".join(f"- {finding}" for finding in item["findings"])
        + "\n\n회사 기준:\n" + json.dumps(item["settings"], ensure_ascii=False)
        + "\n\n조사 담당이 조회한 자료와 결과:\n" + (calls or "(없음)")
        + "\n\n조사 담당의 결정: approve"
        + f"\n\n조사 담당이 적은 근거:\n{item['reason']}"
    )


def check(item, client=None):
    """{verdict, reason}을 돌려준다. 결과를 받지 못하면 넘기고 error를 붙인다(고정 원칙 4와 같다)."""
    client = client or anthropic.Anthropic()
    messages = [{"role": "user", "content": material(item)}]
    try:
        for _ in range(2):  # 도구 없이 글로만 답하면 한 번 더 요청한다
            response = client.messages.create(
                model=MODEL, max_tokens=8000, system=SYSTEM_PROMPT, tools=[SUBMIT],
                output_config={"effort": "medium"}, messages=messages,
            )
            if response.stop_reason in ("refusal", "max_tokens"):
                why = f"모델 응답이 중단됨({response.stop_reason})"
                break
            for block in response.content:
                if block.type == "tool_use" and block.name == "submit_review":
                    return dict(block.input)
            messages += [{"role": "assistant", "content": response.content},
                         {"role": "user", "content": "submit_review 도구로 결과를 제출하세요."}]
            why = "결과를 제출하지 않음"
    except anthropic.APIError as error:  # 연결, 제한 시간, 한도
        why = f"{type(error).__name__}"
    return {"verdict": "escalate", "reason": f"검토 결과를 받지 못해 담당자에게 넘깁니다: {why}", "error": True}


def price_problems(invoice_id, settings):
    """코드의 단가 대조: 청구 단가가 발주일에 유효한 계약 단가(없으면 발주 단가)의 허용 오차를 벗어난 줄들."""
    rows = tools._rows(
        """SELECT il.unit_price AS billed, pl.unit_price AS ordered, pl.item_id, po.supplier_id, po.order_date
           FROM invoice_lines il JOIN po_lines pl ON pl.id = il.po_line_id JOIN purchase_orders po ON po.id = pl.po_id
           WHERE il.invoice_id = ?""", invoice_id)
    problems = []
    for row in rows:
        contract = tools.get_contract_price(row["supplier_id"], row["item_id"], row["order_date"])
        base = contract[0]["unit_price"] if isinstance(contract, list) else row["ordered"]
        if abs(row["billed"] - base) * 100 > settings["price_tolerance_pct"] * base:
            problems.append(f"{row['item_id']}: 청구 단가 {row['billed']}원, 기준 단가 {base}원")
    return problems


def code_problems(invoice_id, settings):
    """넓힌 코드 확인: 단가 대조에 누적 청구 수량, 송장 번호 중복, 합계를 더한다(decision-log.md 5-31)."""
    problems = price_problems(invoice_id, settings)
    rows = tools._rows(
        """SELECT pl.id, pl.item_id, pl.qty AS ordered,
                  (SELECT COALESCE(SUM(r.qty), 0) FROM receipts r WHERE r.po_line_id = pl.id) AS received,
                  (SELECT SUM(o.qty) FROM invoice_lines o JOIN invoices oi ON oi.id = o.invoice_id
                    WHERE o.po_line_id = pl.id AND (oi.id = ?1 OR oi.status != 'rejected')) AS billed
           FROM po_lines pl WHERE pl.id IN (SELECT po_line_id FROM invoice_lines WHERE invoice_id = ?1)""", invoice_id)
    for row in rows:
        for name, base in (("입고 합계", row["received"]), ("발주 수량", row["ordered"])):
            if (row["billed"] - base) * 100 > settings["qty_tolerance_pct"] * base:
                problems.append(f"{row['item_id']}: 누적 청구 {row['billed']}, {name} {base}")
    invoice = tools.get_invoice(invoice_id)
    if tools._rows("SELECT 1 FROM invoices WHERE supplier_id = ? AND invoice_no = ? AND id != ? AND status != 'rejected'",
                   invoice["supplier_id"], invoice["invoice_no"], invoice_id):
        problems.append(f"송장 번호 {invoice['invoice_no']}가 이미 있음")
    line_sum = sum(line["qty"] * line["unit_price"] for line in invoice["lines"])
    if abs(invoice["total_amount"] - line_sum) > settings["total_tolerance_won"]:
        problems.append(f"송장 합계 {invoice['total_amount']}원, 품목별 금액 합 {line_sum}원")
    return problems


def after_approve(invoice_id, settings, findings, result, client=None):
    """조사 에이전트의 승인 결과를 검토하고 그 결과를 decisions에 한 줄 더 남긴다. 검토 결과를 돌려준다."""
    verdict = check({"invoice": tools.get_invoice(invoice_id), "findings": findings, "settings": settings,
                     "tool_calls": result["tool_calls"], "reason": result["reason"]}, client)
    passed = verdict["verdict"] == "pass"
    agent.record(invoice_id, {"decision": "approve" if passed else "escalate",
                              "reason": f"{MARK} {'통과' if passed else '담당자에게 넘김'}: {verdict['reason']}",
                              "supplier_message": "", "tool_calls": []})
    return verdict
