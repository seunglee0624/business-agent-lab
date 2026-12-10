"""발주 에이전트: 구매 요청 한 건을 받아 어느 공급사에 발주할지 정한다.

실행(이 폴더에서):
  .venv/bin/python sourcing.py --dev   개발용 사례(sourcing_cases.py)를 임시 DB에서 처리하고 정답과 비교 (모델 호출, 과금됨)

조사 에이전트(agent.py)와 같은 방식이다: 조회 도구로만 데이터를 보고, 결정은 enum으로 제한한 도구로 내며,
한도는 코드에서 한 번 더 막는다. 호출 루프를 agent.py와 따로 둔 것은 평가를 마친 agent.py를 건드리지 않기 위해서다.
"""
import json
import sqlite3
import sys
import tempfile
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import anthropic

import agent  # .env와 모델 이름
import purchasing
import tools

MAX_ROUNDS = 8
DECISIONS = ["order", "escalate"]


# 조회 도구 --------------------------------------------------------------------

def _request(request_id):
    found = tools._rows(
        """SELECT pr.id, pr.item_id, i.part_no, i.name AS item_name, i.unit, pr.qty, pr.need_by, pr.status
           FROM purchase_requests pr JOIN items i ON i.id = pr.item_id WHERE pr.id = ?""", request_id)
    if not found:
        raise ValueError(f"no purchase request {request_id}")
    return found[0]


def get_supplier_options(request_id, order_date):
    request = _request(request_id)
    day = date.fromisoformat(order_date)
    order_date = day.isoformat()  # 20261005 같은 형식도 SQL의 글자 비교가 맞게 되도록 고쳐 쓴다
    try:
        date.fromisoformat(request["need_by"])
    except ValueError:  # 글자 비교로 넘어가면 엉뚱한 공급사가 후보가 된다
        raise ValueError(f"need_by of request {request_id} is not a date: {request['need_by']!r}") from None
    rows = tools._rows(
        """SELECT si.supplier_id, s.name AS supplier_name, si.lead_time_days, si.min_order_qty,
                  (SELECT c.unit_price FROM contract_prices c
                    WHERE c.supplier_id = si.supplier_id AND c.item_id = si.item_id
                      AND c.valid_from <= ? AND (c.valid_to IS NULL OR c.valid_to >= ?)) AS unit_price
           FROM supplier_items si JOIN suppliers s ON s.id = si.supplier_id
           WHERE si.item_id = ? ORDER BY si.supplier_id""", order_date, order_date, request["item_id"])
    if not rows:
        return f"no supplier supplies item {request['item_id']}"
    for row in rows:
        row["earliest_delivery"] = (day + timedelta(days=row["lead_time_days"])).isoformat()
        row["meets_need_by"] = row["earliest_delivery"] <= request["need_by"]
        row["meets_min_order_qty"] = request["qty"] >= row["min_order_qty"]
        row["order_total"] = None if row["unit_price"] is None else request["qty"] * row["unit_price"]
        row["eligible"] = row["unit_price"] is not None and row["meets_need_by"] and row["meets_min_order_qty"]
    lowest = min((row["unit_price"] for row in rows if row["eligible"]), default=None)
    for row in rows:
        # 가장 싼 단가가 0원이면 비율을 계산할 수 없다
        row["price_over_lowest_eligible_pct"] = round((row["unit_price"] - lowest) / lowest * 100, 2) if row["eligible"] and lowest else None
    return rows


GET_SUPPLIER_OPTIONS = {
    "name": "get_supplier_options",
    "description": (
        "구매 요청의 품목을 공급하는 공급사와 조건을 조회한다. 공급사마다 발주일 기준 계약 단가(unit_price, 없으면 null), "
        "납기 일수, 가장 빠른 입고일(earliest_delivery), 필요일을 맞추는지(meets_need_by), 최소 발주 수량과 충족 여부, "
        "발주 금액(order_total), 후보 여부(eligible: 계약 단가가 있고 필요일과 최소 발주 수량을 모두 충족), "
        "후보 중 가장 싼 단가보다 몇 % 비싼지(price_over_lowest_eligible_pct, 후보가 아니면 null)를 돌려준다. "
        "날짜와 비율은 프로그램이 계산한 값이다."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "request_id": {"type": "integer", "description": "구매 요청 번호."},
            "order_date": {"type": "string", "description": "발주일. YYYY-MM-DD. 받은 '오늘 날짜'를 넣는다."},
        },
        "required": ["request_id", "order_date"],
    },
}


def get_supplier_history(supplier_id):
    if not tools._rows("SELECT 1 FROM suppliers WHERE id = ?", supplier_id):
        raise ValueError(f"no supplier {supplier_id}")
    rows = tools._rows(
        """SELECT f.decision, COUNT(*) AS n FROM invoices i
           JOIN decisions f ON f.id = (SELECT MIN(id) FROM decisions WHERE invoice_id = i.id)
           WHERE i.supplier_id = ? GROUP BY f.decision""", supplier_id)
    counts = {row["decision"]: row["n"] for row in rows}
    total, asked = sum(counts.values()), counts.get("ask_supplier", 0)
    return {"supplier_id": supplier_id, "invoice_count": total, "ask_supplier_count": asked,
            "exception_rate_pct": round(100 * asked / total, 1) if total else None, "first_decisions": counts}


GET_SUPPLIER_HISTORY = {
    "name": "get_supplier_history",
    "description": (
        "공급사의 송장 처리 이력을 조회한다. 처리한 송장 수(invoice_count), 처음 판단이 공급사 문의였던 송장 수(ask_supplier_count), "
        "예외 비율(exception_rate_pct = ask_supplier_count / invoice_count, 송장이 없으면 null), 처음 판단별 건수를 돌려준다. "
        "공급사 문의는 단가 오류, 초과 청구, 중복 청구 같은 공급사 쪽 서류 오류다."
    ),
    "input_schema": {
        "type": "object",
        "properties": {"supplier_id": {"type": "string", "description": "공급사 번호. 예: S01"}},
        "required": ["supplier_id"],
    },
}

SUBMIT = {
    "name": "submit_order_decision",
    "description": "조회를 마친 뒤 최종 결정을 제출한다. 조회 도구와 같은 차례에 부르지 말고 이 도구만 따로 부른다.",
    "strict": True,
    "input_schema": {
        "type": "object",
        "properties": {
            "decision": {"type": "string", "enum": DECISIONS, "description": "order: 공급사 한 곳에 발주. escalate: 구매 담당자에게 넘기기."},
            "supplier_id": {"type": "string", "description": "decision이 order일 때 발주할 공급사 번호. escalate면 빈 문자열."},
            "reason": {"type": "string", "description": "판단 근거. 후보마다 단가, 납기, 이력의 어떤 값을 비교했는지 적는다."},
            "warning": {"type": "string", "description": "발주하지만 담당자가 알아야 할 점(예: 이력이 나쁜 공급사). 없으면 빈 문자열."},
        },
        "required": ["decision", "supplier_id", "reason", "warning"],
        "additionalProperties": False,
    },
}

TOOLS = [GET_SUPPLIER_OPTIONS, GET_SUPPLIER_HISTORY, SUBMIT]
FUNCTIONS = {"get_supplier_options": get_supplier_options, "get_supplier_history": get_supplier_history}

SYSTEM_PROMPT = """당신은 중소 제조업체 구매팀의 발주 담당입니다.
구매 요청 한 건을 받아 어느 공급사에 발주할지 정하거나, 정할 수 없으면 구매 담당자에게 넘깁니다.

받는 것
- 구매 요청(품목, 수량, 필요일), 오늘 날짜, 회사 기준.
- 조회 결과의 날짜, 금액, 비율은 프로그램이 계산한 값입니다. 다시 계산하지 말고 그대로 쓰세요.
- 기준 수치는 회사 기준에 주어진 값만 씁니다. 스스로 정하지 마세요.

조사 방법
- 데이터는 조회 도구로만 볼 수 있습니다. 먼저 공급사와 조건을 조회하고, 판단에 필요한 공급사의 이력을 조회합니다.
- 조회한 값을 근거로 판단합니다. 조회하지 않은 사실을 추측해서 근거로 쓰지 마세요.

결정 기준
- 후보는 계약 단가가 있고, 필요일까지 입고할 수 있고, 요청 수량이 최소 발주 수량 이상인 공급사입니다(조회 결과의 eligible).
- 기본은 후보 중 단가가 가장 낮은 공급사에 발주합니다.
- 이력 반영: 가장 싼 후보의 예외 비율이 기준(exception_rate_pct) 이상이면 이력이 나쁜 공급사입니다. 이때 예외 비율이 기준보다 낮은 다른 후보가 있고, 그 후보의 단가가 가장 싼 후보보다 허용 폭(price_premium_pct) 이하로만 비싸면 그 후보에 발주합니다. 그런 후보가 없으면 가장 싼 후보에 발주하고 warning에 그 공급사의 예외 비율을 적습니다.
- 처리한 송장 수가 최소 건수(min_history_invoices)보다 적은 공급사는 예외 비율을 판단에 쓰지 않습니다. 이력이 나쁘다고도 좋다고도 보지 않습니다.
- escalate: 후보가 하나도 없을 때, 고른 공급사의 발주 금액이 에이전트 발주 한도(agent_order_limit_won)를 넘을 때, 위 기준으로 설명되지 않는 낯선 상황이거나 자료가 서로 모순될 때. 억지로 발주하지 마세요.

조사를 마치면 submit_order_decision 도구로 결정 하나를 제출합니다. 글로만 답하고 끝내면 안 됩니다.
reason에는 후보마다 어떤 값을 비교했는지 숫자와 함께 적습니다."""


def prompt_version():
    """지시문과 도구 정의의 지문. 평가 뒤에 고쳤는지 결과 파일로 확인할 수 있다."""
    import hashlib
    return hashlib.sha256((SYSTEM_PROMPT + json.dumps(TOOLS, ensure_ascii=False, sort_keys=True)).encode()).hexdigest()[:12]


def decide(request_id, today, settings, client=None):
    """구매 요청 한 건을 조사해 {decision, supplier_id, reason, warning, tool_calls}를 돌려준다."""
    client = client or anthropic.Anthropic()
    content = ("구매 요청:\n" + json.dumps(_request(request_id), ensure_ascii=False, indent=2)
               + f"\n\n오늘 날짜: {today}\n\n회사 기준:\n" + json.dumps(settings, ensure_ascii=False, indent=2))
    messages = [{"role": "user", "content": content}]
    calls = []

    def give_up(why):
        return {"decision": "escalate", "supplier_id": "", "reason": f"에이전트가 결정을 내지 못했습니다: {why}", "warning": "", "tool_calls": calls}

    for _ in range(MAX_ROUNDS):
        response = client.messages.create(model=agent.MODEL, max_tokens=16000, system=SYSTEM_PROMPT, tools=TOOLS,
                                          output_config={"effort": "medium"}, messages=messages)
        if response.stop_reason in ("refusal", "max_tokens"):
            return give_up(f"모델 응답이 중단됨({response.stop_reason})")
        messages.append({"role": "assistant", "content": response.content})
        uses = [block for block in response.content if block.type == "tool_use"]
        if not uses:
            messages.append({"role": "user", "content": "submit_order_decision 도구로 결정을 제출하세요."})
            continue
        looked_up = any(block.name != SUBMIT["name"] for block in uses)
        results = []
        for block in uses:
            if block.name == SUBMIT["name"]:
                if not looked_up:
                    return {**block.input, "tool_calls": calls}
                text, is_error = "조회 결과를 확인한 뒤 submit_order_decision만 따로 호출하세요.", True
            else:
                function = FUNCTIONS.get(block.name)
                try:
                    text, is_error = (json.dumps(function(**block.input), ensure_ascii=False), False) if function else (f"unknown tool: {block.name}", True)
                except (ValueError, TypeError, sqlite3.Error) as error:
                    text, is_error = f"error: {error}", True
                calls.append({"tool": block.name, "input": block.input, "result": text, "is_error": is_error})
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": text, "is_error": is_error})
        messages.append({"role": "user", "content": results})
    return give_up(f"모델 호출 {MAX_ROUNDS}회 안에 결정을 제출하지 않음")


def place_order(request_id, supplier_id, today):
    """발주서를 만들고 구매 요청을 발주함으로 바꾼다. 조건이 맞지 않으면 ValueError."""
    request = _request(request_id)
    if request["status"] not in ("open", "escalated"):
        raise ValueError(f"구매 요청 {request_id}는 이미 처리됐습니다")
    options = get_supplier_options(request_id, today)
    chosen = [row for row in options if row["supplier_id"] == supplier_id] if isinstance(options, list) else []
    if not chosen or chosen[0]["unit_price"] is None:
        raise ValueError(f"공급사 {supplier_id}는 이 품목의 유효한 계약 단가가 없습니다")
    po_id = f"PO-R{request_id:03d}"
    with closing(sqlite3.connect(tools.DB_PATH)) as db, db:
        db.execute("INSERT INTO purchase_orders VALUES (?, ?, ?, 'open')", (po_id, supplier_id, today))
        db.execute("INSERT INTO po_lines (po_id, item_id, qty, unit_price) VALUES (?, ?, ?, ?)",
                   (po_id, request["item_id"], request["qty"], chosen[0]["unit_price"]))
        db.execute("UPDATE purchase_requests SET status = 'ordered', po_id = ? WHERE id = ?", (po_id, request_id))
    return po_id, chosen[0]["order_total"]


def record(request_id, result, decided_by="agent"):
    with closing(sqlite3.connect(tools.DB_PATH)) as db, db:
        db.execute("INSERT INTO sourcing_decisions (request_id, decided_by, decision, supplier_id, reason, tool_calls) VALUES (?, ?, ?, ?, ?, ?)",
                   (request_id, decided_by, result["decision"], result["supplier_id"] or None,
                    result["reason"] + (f"\n[경고] {result['warning']}" if result.get("warning") else ""),
                    json.dumps(result["tool_calls"], ensure_ascii=False)))
        if result["decision"] in ("escalate", "cancel"):
            db.execute("UPDATE purchase_requests SET status = ? WHERE id = ?",
                       ("escalated" if result["decision"] == "escalate" else "cancelled", request_id))


def review(request_id, action, supplier_id, note, today):
    """구매 담당자가 넘어온 요청을 처리한다: 공급사를 골라 발주하거나 요청을 취소한다.

    담당자는 납기가 늦거나 한도를 넘는 공급사도 고를 수 있다. 그 품목의 유효한 계약 단가는 있어야 한다.
    """
    if action not in ("order", "cancel"):
        raise ValueError("발주 또는 취소만 고를 수 있습니다")
    if not note.strip():
        raise ValueError("사유를 적어야 합니다")
    if _request(request_id)["status"] != "escalated":
        raise ValueError(f"구매 요청 {request_id}는 담당자 대기 상태가 아닙니다")
    if action == "order":
        place_order(request_id, supplier_id, today)
    record(request_id, {"decision": action, "supplier_id": supplier_id if action == "order" else "", "reason": note.strip(), "tool_calls": []}, "human")


def process(request_id, today, settings, client=None):
    """구매 요청 한 건을 처리한다: 에이전트 결정 → 코드 확인 → 발주서 생성 → 기록."""
    if _request(request_id)["status"] != "open":
        raise ValueError(f"구매 요청 {request_id}는 발주 대기 상태가 아닙니다")
    result = decide(request_id, today, settings, client)
    if result["decision"] == "order":
        problem = None
        try:
            options = get_supplier_options(request_id, today)
        except ValueError as error:  # 필요일이 날짜가 아닌 요청: 예외로 끝내지 않고 담당자에게 넘긴다
            options, problem = [], f"후보를 확인할 수 없어({error})"
        chosen = [row for row in options if row["supplier_id"] == result["supplier_id"]] if isinstance(options, list) else []
        if problem:
            pass
        elif not chosen or chosen[0]["unit_price"] is None:
            problem = f"고른 공급사 {result['supplier_id']!r}는 이 품목의 유효한 계약 단가가 없어"
        elif chosen[0]["order_total"] > settings["agent_order_limit_won"]:
            # 한도는 지시문에만 맡기지 않고 코드로도 막는다.
            problem = f"발주 금액 {chosen[0]['order_total']}원이 에이전트 발주 한도 {settings['agent_order_limit_won']}원을 넘어"
        elif not chosen[0]["eligible"]:
            # 필요일과 최소 발주 수량도 지시문에만 맡기지 않는다. 담당자는 review()로 이런 공급사도 고를 수 있다.
            problem = f"고른 공급사 {result['supplier_id']!r}는 필요일이나 최소 발주 수량을 맞추지 못해"
        if problem:
            result = {**result, "decision": "escalate", "supplier_id": "", "warning": "",
                      "reason": f"[프로그램] {problem} 담당자에게 넘김. 에이전트의 원래 판단(발주 {result['supplier_id']}): {result['reason']}"}
        else:
            place_order(request_id, result["supplier_id"], today)
    record(request_id, result)
    return result


def run_dev():
    import seed
    import sourcing_cases as cases
    settings, original, correct = purchasing.load_settings(), tools.DB_PATH, 0
    try:
        with tempfile.TemporaryDirectory() as folder:
            tools.DB_PATH = Path(folder) / "sourcing.db"
            seed.build(tools.DB_PATH, cases)
            for request in cases.REQUESTS:
                result = process(request["id"], cases.TODAY, settings)
                got = (result["decision"], result["supplier_id"] or None)
                ok = got == request["expected"]
                correct += ok
                print(f"{'O' if ok else 'X'} {request['case']} {request['type']} | 정답 {request['expected']} | 결과 {got}")
                print(f"  근거: {result['reason']}")
                if result.get("warning"):
                    print(f"  경고: {result['warning']}")
                print("  조회:", ", ".join(f"{call['tool']}({list(call['input'].values())[0]})" for call in result["tool_calls"]))
    finally:
        tools.DB_PATH = original
    print(f"\n일치 {correct}/{len(cases.REQUESTS)}")


if __name__ == "__main__":
    if sys.argv[1:] != ["--dev"]:
        sys.exit(__doc__)
    run_dev()
