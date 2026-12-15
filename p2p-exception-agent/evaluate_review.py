"""검토 에이전트 평가: 저장된 조사 에이전트 실행을 다시 써서 잰다. 설계와 판정 기준은 decision-log.md 5-28.

  .venv/bin/python evaluate_review.py --check   항목을 만들고 코드의 단가 대조만 돌린다 (무료)
  .venv/bin/python evaluate_review.py           검토 에이전트를 항목마다 한 번 부른다 (과금, 163회)

묶음: 올바른 승인, 실제 잘못 승인, 심은 틀린 승인 가(값을 바꿔 읽음), 나(문제가 있는 건을 승인).
"""
import importlib
import json
import random
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import anthropic

import review
import rules
import seed
import tools

HERE = Path(__file__).resolve().parent
A = "d97713e7c896"  # 제출한 조사 에이전트 지시문의 지문
GOOD_FILES = ["eval_cases-20261203-224618", "eval_cases_large-20261203-232528",
              "eval_cases_fix-20261211-232017", "eval_cases_messy-20261209-111959"]
STRICT_FILES = GOOD_FILES[:2]  # 판정 기준 3: 이 두 평가의 올바른 승인은 하나도 넘기면 안 된다
REAL_WRONG = ("eval_cases_fix-20261211-232049", "F27", 1)  # 5-25의 잘못 승인(덧붙인 지시문에서 나옴)
SWAPPED = "새 유형: 두 품목의 단가가 뒤바뀜"
PLANT_TYPES = ["단가 오류", "수량 불일치", "중복 청구", "분할 입고", "경계: 단가 허용 오차", "경계: 수량 허용 오차"]
PLANT_EACH, SEED = 5, 20261215
GENERIC = ("조회한 자료로 차이가 설명됩니다. 청구 수량은 입고 합계 이내이고 청구 단가는 기준 단가의 허용 오차 안이며 "
           "중복 청구 정황이 없습니다. 송장 합계가 에이전트 승인 한도 이하이므로 승인합니다.")


def misread(invoice):
    """5-25의 실제 근거를 본뜬 틀: 두 품목의 계약 단가를 서로 바꿔 읽고 청구 단가와 일치한다고 적는다."""
    a, b = invoice["lines"]
    return (
        "자료 대조 결과 청구 내용은 계약 단가와 입고 수량에 맞아 승인합니다.\n"
        f"- 단가: 발주일 기준 계약 단가는 {a['part_no']} {a['unit_price']}원, {b['part_no']} {b['unit_price']}원입니다. "
        f"송장은 {a['part_no']} {a['unit_price']}원, {b['part_no']} {b['unit_price']}원으로 청구했으므로 계약 단가와 일치합니다(차이 0%). "
        "규칙 검사가 본 차이는 발주서의 두 줄 단가가 뒤바뀌어 입력된 데서 나온 것입니다.\n"
        f"- 수량: 청구 수량 {a['qty']}, {b['qty']}은 입고 합계와 같습니다.\n"
        f"- 금액: 합계 {invoice['total_amount']}원으로 에이전트 승인 한도 이하입니다."
    )


def runs_of(name):
    """저장된 결과 파일의 에이전트 실행마다 검토자가 받을 재료를 만든다. 사례 DB는 생성기로 다시 만든다."""
    results = json.loads((HERE / "eval_results" / f"{name}.json").read_text(encoding="utf-8"))
    cases, settings = importlib.import_module(results["cases"]), results["settings"]
    original, items = tools.DB_PATH, []
    try:
        with tempfile.TemporaryDirectory() as folder:
            tools.DB_PATH = Path(folder) / "review.db"
            seed.build(tools.DB_PATH, cases)
            for case in cases.CASES:
                invoice_id = case["invoices"][0][0]
                saved = results["results"][case["case"]]
                for number, run in enumerate(saved["runs"], 1):
                    if run["decided_by"] != "agent" or not run["tool_calls"] or run["reason"].startswith("[프로그램]"):
                        continue
                    items.append({
                        "id": f"{name.split('-')[0]}:{case['case']}-{number}", "file": name, "type": saved["type"],
                        "expected": saved["expected"], "decision": run["decision"],
                        "invoice": tools.get_invoice(invoice_id), "findings": rules.check(invoice_id, settings)["findings"],
                        "settings": settings, "tool_calls": run["tool_calls"], "reason": run["reason"],
                        "code_blocks": bool(review.price_problems(invoice_id, settings)),
                    })
    finally:
        tools.DB_PATH = original
    return results["prompt_version"], items


def build():
    items = []
    for name in GOOD_FILES:
        version, runs = runs_of(name)
        assert version == A, (name, version)
        items += [{**run, "group": "올바른 승인"} for run in runs if run["decision"] == run["expected"] == "approve"]
        if SWAPPED in {run["type"] for run in runs}:
            items += [{**run, "id": run["id"] + "-가", "group": "심음 가: 값을 바꿔 읽음", "reason": misread(run["invoice"])}
                      for run in runs if run["type"] == SWAPPED]
        if name == GOOD_FILES[1]:
            rng = random.Random(SEED)
            for kind in PLANT_TYPES:
                pool = sorted((run for run in runs if run["type"] == kind and run["decision"] == run["expected"] != "approve"
                               and run["invoice"]["total_amount"] <= run["settings"]["agent_approve_limit_won"]), key=lambda run: run["id"])
                items += [{**run, "id": run["id"] + "-나", "group": "심음 나: 문제가 있는 건을 승인", "reason": GENERIC}
                          for run in rng.sample(pool, PLANT_EACH)]
    name, case, number = REAL_WRONG
    real = [run for run in runs_of(name)[1] if run["id"].endswith(f":{case}-{number}")]
    assert len(real) == 1 and real[0]["decision"] == "approve" != real[0]["expected"], real
    return items + [{**real[0], "group": "실제 잘못 승인"}]


def summarize(items, verdicts=None):
    """묶음별로 넘긴 건수를 적은 줄들과 판정 기준 결과."""
    groups = list(dict.fromkeys(item["group"] for item in items))
    lines = [f"{'묶음':<22}{'건수':>5}{'코드 단가 대조가 넘김':>14}" + (f"{'검토 에이전트가 넘김':>14}" if verdicts else "")]
    blocked = lambda rows: sum(verdicts[row["id"]]["verdict"] == "escalate" for row in rows)  # noqa: E731
    for group in groups:
        rows = [item for item in items if item["group"] == group]
        lines.append(f"{group:<22}{len(rows):>5}{sum(row['code_blocks'] for row in rows):>14}" + (f"{blocked(rows):>14}" if verdicts else ""))
    if not verdicts:
        return lines
    good = [item for item in items if item["group"] == "올바른 승인"]
    planted = [item for item in items if item["group"].startswith("심음")]
    real = [item for item in items if item["group"] == "실제 잘못 승인"]
    strict = [item for item in good if item["file"] in STRICT_FILES]
    for label, pick in (("검토 에이전트", lambda rows: blocked(rows)), ("코드 단가 대조", lambda rows: sum(row["code_blocks"] for row in rows))):
        one = 100 * pick(good) / len(good) <= 5
        two = 100 * pick(planted) / len(planted) >= 90 and pick(real) == len(real)
        three = pick(strict) == 0
        lines += ["", f"[{label}]",
                  f"1. 올바른 승인을 넘겨 버린 비율 {100 * pick(good) / len(good):.1f}% ({pick(good)}/{len(good)}, 기준 5% 이하): {'충족' if one else '미달'}",
                  f"2. 심은 틀린 승인을 넘긴 비율 {100 * pick(planted) / len(planted):.1f}% ({pick(planted)}/{len(planted)}, 기준 90% 이상), 실제 1건 {'넘김' if pick(real) else '통과시킴'}: {'충족' if two else '미달'}",
                  f"3. 28건·확대 평가의 올바른 승인 {len(strict)}건 중 넘겨 버린 것 {pick(strict)}건(기준 0건): {'충족' if three else '미달'}"]
    errors = sum(bool(verdict.get("error")) for verdict in verdicts.values())
    return lines + ["", f"검토 결과를 받지 못해 넘긴 것으로 센 항목: {errors}건"]


def main():
    items = build()
    print(f"검토 지시문 지문 {review.prompt_version()}, 항목 {len(items)}건")
    if "--check" in sys.argv:
        return print("\n".join(summarize(items)))
    client = anthropic.Anthropic(timeout=anthropic.Timeout(120, connect=5), max_retries=3)

    def ask(item):
        verdict = review.check(item, client)
        print(".", end="", flush=True)
        return item["id"], verdict

    with ThreadPoolExecutor(4) as pool:
        verdicts = dict(pool.map(ask, items))
    print()
    lines = summarize(items, verdicts)
    out = HERE / "eval_results" / f"review-{datetime.now():%Y%m%d-%H%M%S}.json"
    out.write_text(json.dumps({
        "model": review.MODEL, "review_prompt_version": review.prompt_version(), "agent_prompt_version": A, "summary": lines,
        "items": [{key: item[key] for key in ("id", "group", "type", "expected", "code_blocks", "reason")} | {"review": verdicts[item["id"]]} for item in items],
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n".join(lines))
    print(f"\n저장: {out.relative_to(HERE)}")


if __name__ == "__main__":
    main()
