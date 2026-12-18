"""LLM 채점자: 에이전트의 판단 근거를 다른 회사 모델이 채점한다.

결정값이 정답과 같은지는 evaluate.py가 본다. 여기서는 근거의 질만 본다. 채점자에게 정답은 알려 주지 않는다.
채점자가 믿을 만한지 보려고 두 가지를 함께 한다.
  - 심은 오류: 실제 근거 일부의 숫자를 바꾸거나 결정을 다른 값으로 바꿔 넣고, 채점자가 잡아내는지 본다.
  - 직접 채점: 12건을 따로 채점해 채점자와 비교한다. 실제로는 사람이 아니라 Claude Code가 채점했다(어느 것이 심은 오류인지는 채점지에 표시하지 않는다).

실행(이 폴더에서):
  .venv/bin/python judge.py eval_results/파일.json --dry      채점할 건수와 채점자에게 보낼 글 하나를 본다 (무료)
  .venv/bin/python judge.py eval_results/파일.json            채점한다 (OpenRouter 과금)
  .venv/bin/python judge.py eval_results/파일.json --sheet    직접 채점지(human-grading.md, human_grades.csv)를 만든다
  .venv/bin/python judge.py eval_results/파일.json --compare  직접 채점과 채점자를 비교한다
"""
import csv
import importlib
import json
import os
import random
import re
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import agent  # .env도 여기서 읽는다
import rules
import seed
import tools

HERE = Path(__file__).resolve().parent
JUDGE_MODEL = "openai/gpt-6-luna"
SEED = 20261204
PLANT = 10      # 심은 오류: 종류마다 이만큼
SHEET = (8, 2, 2)  # 직접 채점지: 실제 근거, 숫자를 바꾼 것, 결정을 바꾼 것

QUESTIONS = {
    "numbers_match": "근거에 적힌 숫자와 사실이 송장, 불일치 내역, 조회 결과와 일치하는가",
    "decision_follows": "근거에 적은 사실에 회사 결정 기준을 적용하면 제출한 결정이 나오는가",
    "lookups_sufficient": "근거가 기대는 사실을 모두 조회했는가 (조회하지 않은 것을 추측해 근거로 쓰지 않았는가)",
}

JUDGE_PROMPT = """당신은 구매–지급 업무의 감사 담당입니다. 송장 조사 에이전트가 낸 결정과 근거를 검토합니다.
에이전트가 받은 지시문, 송장, 불일치 내역, 회사 기준, 에이전트가 조회한 자료와 그 결과, 제출한 결정과 근거를 받습니다.
결정이 옳은 결정인지가 아니라 근거가 자료와 맞고 결정과 이어지는지를 봅니다. 아래 세 가지를 각각 예(true)/아니오(false)로 답하세요.

- numbers_match: {numbers_match}. 숫자 하나라도 자료와 다르면 false.
- decision_follows: {decision_follows}. 근거가 말하는 결론과 제출한 결정이 다르면 false.
- lookups_sufficient: {lookups_sufficient}.

근거를 자료와 하나씩 대조한 뒤 답하세요. comment에는 false로 답한 이유를, 모두 true면 확인한 내용을 한두 문장으로 적습니다.""".format(**QUESTIONS)

SCHEMA = {
    "type": "object",
    "properties": {"comment": {"type": "string"}, **{key: {"type": "boolean"} for key in QUESTIONS}},
    "required": ["comment", *QUESTIONS],
    "additionalProperties": False,
}

_NUMBER = re.compile(r"(?<![-\d,.A-Za-z])(?:\d{1,3}(?:,\d{3})+|\d{3,})(?![-\d,.])")
_SWAP = {"approve": "ask_supplier", "ask_supplier": "approve", "hold": "approve", "escalate": "approve"}


def corrupt_number(reason):
    """근거의 첫 숫자(번호·날짜 제외)를 30% 키운 글을 돌려준다. 바꿀 숫자가 없으면 None."""
    found = _NUMBER.search(reason)
    if not found:
        return None
    old = found.group()
    new = round(int(old.replace(",", "")) * 1.3)
    return _NUMBER.sub(lambda m: (f"{new:,}" if "," in old else str(new)) if m.group() == old else m.group(), reason)


def build_items(results):
    """채점할 항목을 만든다: 에이전트가 결정한 모든 회차 + 심은 오류."""
    cases = importlib.import_module(results["cases"])
    settings = results["settings"]
    original = tools.DB_PATH
    items = []
    try:
        with tempfile.TemporaryDirectory() as folder:
            tools.DB_PATH = Path(folder) / "judge.db"
            seed.build(tools.DB_PATH, cases)
            for case in cases.CASES:
                invoice_id = case["invoices"][0][0]
                for number, run in enumerate(results["results"][case["case"]]["runs"], 1):
                    if run["decided_by"] != "agent" or not run["tool_calls"]:
                        continue  # 규칙이 결정했거나 에이전트가 결정을 내지 못한 건은 채점할 근거가 없다
                    items.append({
                        "id": f"{case['case']}-{number}", "variant": "real",
                        "invoice": tools.get_invoice(invoice_id),
                        "findings": rules.check(invoice_id, settings)["findings"], "settings": settings,
                        "tool_calls": run["tool_calls"], "decision": run["decision"],
                        "reason": run["reason"], "supplier_message": run["supplier_message"],
                    })
    finally:
        tools.DB_PATH = original

    rng = random.Random(SEED)
    pool = [item for item in items if item["reason"].startswith("[프로그램]") is False]
    planted = []
    for item in rng.sample(pool, min(PLANT * 2, len(pool))):
        if len(planted) < PLANT:
            changed = corrupt_number(item["reason"])
            if changed and changed != item["reason"]:
                planted.append({**item, "id": item["id"] + "-num", "variant": "number", "reason": changed})
                continue
        planted.append({**item, "id": item["id"] + "-dec", "variant": "decision", "decision": _SWAP[item["decision"]]})
    return items + planted


def material(item):
    """채점자와 사람이 똑같이 보는 글."""
    calls = "\n".join(
        f"- {call['tool']}({json.dumps(call['input'], ensure_ascii=False)})"
        f"{' [오류]' if call['is_error'] else ''} → {call['result']}"
        for call in item["tool_calls"]
    )
    return (
        "송장:\n" + json.dumps(item["invoice"], ensure_ascii=False, indent=2)
        + "\n\n규칙 검사가 찾은 불일치 내역:\n" + "\n".join(f"- {finding}" for finding in item["findings"])
        + "\n\n회사 기준:\n" + json.dumps(item["settings"], ensure_ascii=False)
        + "\n\n에이전트가 조회한 자료와 결과:\n" + calls
        + f"\n\n에이전트가 제출한 결정: {item['decision']}"
        + f"\n\n에이전트가 적은 근거:\n{item['reason']}"
        + (f"\n\n공급사 문의 초안:\n{item['supplier_message']}" if item["supplier_message"] else "")
    )


def ask_judge(item):
    body = {
        "model": JUDGE_MODEL,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": JUDGE_PROMPT},
            {"role": "user", "content": "에이전트가 받은 지시문:\n" + agent.SYSTEM_PROMPT + "\n\n---\n\n" + material(item)},
        ],
        "response_format": {"type": "json_schema", "json_schema": {"name": "grade", "strict": True, "schema": SCHEMA}},
    }
    request = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        reply = json.load(response)
    if "choices" not in reply:
        raise RuntimeError(f"채점자 응답 오류: {json.dumps(reply, ensure_ascii=False)[:300]}")
    return json.loads(reply["choices"][0]["message"]["content"])


def judge(items, ask=ask_judge):
    grades = {}
    for item in items:
        for attempt in range(3):  # 가끔 나는 네트워크·형식 오류는 다시 묻는다
            try:
                grades[item["id"]] = ask(item)
                break
            except Exception as error:  # noqa: BLE001
                if getattr(error, "code", None) == 402:  # 크레딧이 없으면 나머지도 모두 실패하므로 바로 멈춘다
                    sys.exit("\nOpenRouter 크레딧이 부족합니다(HTTP 402). openrouter.ai/settings/credits에서 충전한 뒤 다시 실행하세요.")
                if attempt == 2:
                    grades[item["id"]] = {"error": str(error)}
                else:
                    time.sleep(5 * (attempt + 1))
        print(".", end="", flush=True)
    print()
    return grades


def summarize(items, grades):
    lines = []
    real = [grades[item["id"]] for item in items if item["variant"] == "real" and "error" not in grades[item["id"]]]
    lines.append(f"실제 근거 {len(real)}건 중 '예' 비율")
    for key, text in QUESTIONS.items():
        lines.append(f"  {100 * sum(grade[key] for grade in real) / len(real):5.1f}%  {text}")
    lines.append(f"  세 항목 모두 '예': {100 * sum(all(grade[key] for key in QUESTIONS) for grade in real) / len(real):.1f}%")
    for variant, key, label in (("number", "numbers_match", "숫자를 바꾼 근거"), ("decision", "decision_follows", "결정을 바꾼 근거")):
        planted = [grades[item["id"]] for item in items if item["variant"] == variant and "error" not in grades[item["id"]]]
        if planted:
            caught = sum(not grade[key] for grade in planted)
            lines.append(f"심은 오류({label}) {len(planted)}건 중 잡아낸 것: {caught}건 ({100 * caught / len(planted):.0f}%)")
    errors = sum("error" in grade for grade in grades.values())
    if errors:
        lines.append(f"채점하지 못한 건: {errors}건")
    return lines


def make_sheet(items, grades, folder):
    """직접 채점지를 만든다. 어느 것이 심은 오류인지는 sheet.json에만 적는다."""
    rng = random.Random(SEED + 1)
    picked = []
    for variant, count in zip(("real", "number", "decision"), SHEET):
        pool = [item for item in items if item["variant"] == variant and "error" not in grades[item["id"]]]
        picked += rng.sample(pool, min(count, len(pool)))
    rng.shuffle(picked)
    names = {f"H{number:02d}": item for number, item in enumerate(picked, 1)}
    (folder / "sheet.json").write_text(json.dumps({name: item["id"] for name, item in names.items()}, indent=2), encoding="utf-8")
    text = ["# 직접 채점지", "",
            "항목마다 자료와 에이전트의 근거를 읽고, `human_grades.csv`의 같은 번호 줄에 세 가지를 y 또는 n으로 적는다.", ""]
    text += [f"- **{key}**: {question}" for key, question in QUESTIONS.items()]
    text += ["", "숫자 하나라도 자료와 다르면 numbers_match는 n. 근거가 말하는 결론과 제출한 결정이 다르면 decision_follows는 n.",
             "결정 기준은 `design-form.md`와 `agent.py`의 지시문에 있다. 일부 항목에는 일부러 오류를 넣었다."]
    for name, item in names.items():
        text += ["", f"## {name}", "", "```", material(item), "```"]
    (HERE / "human-grading.md").write_text("\n".join(text) + "\n", encoding="utf-8")
    grades_path = HERE / "human_grades.csv"
    if grades_path.exists():
        return [f"{grades_path.name}가 이미 있어 덮어쓰지 않았습니다. 새로 만들려면 지우고 다시 실행하세요."]
    with grades_path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(["id", *QUESTIONS])
        writer.writerows([name, "", "", ""] for name in names)
    return [f"human-grading.md를 읽고 human_grades.csv에 y/n을 적으세요. 항목 {len(names)}건."]


def compare(grades, folder):
    names = json.loads((folder / "sheet.json").read_text(encoding="utf-8"))
    with (HERE / "human_grades.csv").open(encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    lines, same, total = [], 0, 0
    for key, text in QUESTIONS.items():
        agree = differ = 0
        for row in rows:
            answer = row[key].strip().lower()
            if answer not in ("y", "n"):
                raise ValueError(f"{row['id']}의 {key} 칸이 y/n이 아닙니다: {row[key]!r}")
            if (answer == "y") == grades[names[row["id"]]][key]:
                agree += 1
            else:
                differ += 1
                lines.append(f"  다름: {row['id']}({names[row['id']]}) {key}: 사람 {answer}, 채점자 {'y' if answer == 'n' else 'n'}")
        same, total = same + agree, total + agree + differ
        lines.insert(0, f"{100 * agree / (agree + differ):5.1f}%  {text}")
    return [f"직접 채점 {len(rows)}건과 채점자의 일치율: 전체 {100 * same / total:.1f}%"] + lines


def main():
    args = sys.argv[1:]
    if not args:
        sys.exit(__doc__)
    source = Path(args[0])
    results = json.loads(source.read_text(encoding="utf-8"))
    folder = HERE / "judge_results" / source.stem
    saved = folder / "grades.json"
    items = build_items(results)
    if "--dry" in args:
        kinds = [item["variant"] for item in items]
        print(f"채점할 항목 {len(items)}건: 실제 {kinds.count('real')}, 숫자 바꿈 {kinds.count('number')}, 결정 바꿈 {kinds.count('decision')}")
        print(f"채점자 {JUDGE_MODEL}\n\n{JUDGE_PROMPT}\n\n---\n\n{material(items[-1])}")
        return
    if "--sheet" in args or "--compare" in args:
        grades = json.loads(saved.read_text(encoding="utf-8"))["grades"]
        print("\n".join(make_sheet(items, grades, folder) if "--sheet" in args else compare(grades, folder)))
        return
    folder.mkdir(parents=True, exist_ok=True)
    print(f"채점: {source.name}, 항목 {len(items)}건, 채점자 {JUDGE_MODEL}")
    grades = judge(items)
    summary = summarize(items, grades)
    saved.write_text(json.dumps({
        "source": source.name, "judge_model": JUDGE_MODEL, "judge_prompt": JUDGE_PROMPT, "summary": summary,
        "variants": {item["id"]: item["variant"] for item in items}, "grades": grades,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n".join(summary))
    print(f"채점 결과: {saved.relative_to(HERE)}")


if __name__ == "__main__":
    main()
