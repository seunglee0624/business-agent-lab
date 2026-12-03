"""평가 실행기: 사례 파일을 여러 번 돌려 결정값을 정답과 비교한다.

실행(이 폴더에서):
  .venv/bin/python evaluate.py dev_cases            개발용 사례, 3회
  .venv/bin/python evaluate.py eval_cases --runs 3  평가용 사례
  .venv/bin/python evaluate.py eval_cases --check   형식만 확인 (모델을 부르지 않음, 무료)
모델을 부르므로 과금된다. 화면에는 합계만 나오고, 사례별 내용은 eval_results/의 JSON에 저장된다.

사례 파일은 dev_cases.py와 같은 형식의 모듈이다. 사례에 "unfamiliar": True를 붙이면
낯선 유형으로 세어, 담당자에게 넘긴 비율을 따로 보고한다.
p2p.db는 건드리지 않는다. 회차마다 임시 DB를 새로 만든다.
"""
import argparse
import hashlib
import importlib
import json
import statistics
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import anthropic

import agent
import rules
import run
import seed
import tools

HERE = Path(__file__).resolve().parent


def prompt_version():
    """지시문과 도구 정의의 지문. 평가 뒤에 지시문을 고쳤는지 결과 파일로 확인할 수 있다."""
    text = agent.SYSTEM_PROMPT + json.dumps(agent.TOOLS, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def baseline(invoice_id, settings):
    """단순 규칙 기준선: 모델 없이 불일치 종류만 보고 정한다. 다른 자료는 조회하지 않는다."""
    verdict = rules.check(invoice_id, settings)
    if verdict["result"] != "agent":
        return verdict["result"]
    if verdict["kinds"] & {"price", "duplicate"}:
        return "ask_supplier"
    if "qty_receipt" in verdict["kinds"]:
        return "hold"
    return "escalate"


def validate(cases):
    """돈을 쓰기 전에 사례 파일의 모양을 확인한다."""
    seen = set()
    for case in cases.CASES:
        name = case.get("case", "?")
        missing = {"case", "type", "expected", "pos", "receipts", "invoices"} - case.keys()
        if missing:
            raise ValueError(f"사례 {name}: 빠진 항목 {sorted(missing)}")
        if name in seen:
            raise ValueError(f"사례 번호가 겹칩니다: {name}")
        seen.add(name)
        if case["expected"][1] not in agent.DECISIONS:
            raise ValueError(f"사례 {name}: 정답 {case['expected'][1]!r}은 {agent.DECISIONS} 중 하나여야 합니다")
        if not case["invoices"]:
            raise ValueError(f"사례 {name}: 처리할 송장이 없습니다")


def check_only(cases):
    """모델 없이 형식과 규칙 단계만 확인한다. 사례 내용은 출력하지 않고 번호만 쓴다."""
    validate(cases)
    settings = rules.load_settings()
    original = tools.DB_PATH
    lines = []
    try:
        with tempfile.TemporaryDirectory() as folder:
            tools.DB_PATH = Path(folder) / "check.db"
            seed.build(tools.DB_PATH, cases)
            to_agent = 0
            for case in cases.CASES:
                verdict = rules.check(case["invoices"][0][0], settings)
                by_rule = verdict["result"] != "agent"
                to_agent += not by_rule
                if case["expected"][0] == "rule" and not by_rule:
                    lines.append(f"  {case['case']}: 정답은 규칙이 결정한다고 적었지만 규칙은 에이전트로 넘김")
                elif case["expected"][0] == "agent" and by_rule:
                    lines.append(f"  {case['case']}: 정답은 에이전트가 결정한다고 적었지만 규칙이 결정함")
                elif by_rule and verdict["result"] != case["expected"][1]:
                    lines.append(f"  {case['case']}: 규칙의 결정이 정답과 다름")
    finally:
        tools.DB_PATH = original
    head = f"형식 OK: 사례 {len(cases.CASES)}건, 규칙이 결정 {len(cases.CASES) - to_agent}건, 에이전트로 {to_agent}건"
    return [head] + (["정답을 다시 확인할 사례:"] + lines if lines else ["규칙 단계는 적어 둔 정답과 맞음"])


def evaluate(cases, runs, client=None):
    """사례별로 {type, expected, unfamiliar, baseline, runs: [회차별 결과]}를 돌려준다."""
    validate(cases)
    settings = rules.load_settings()
    results = {
        case["case"]: {"type": case["type"], "expected": case["expected"][1],
                       "unfamiliar": bool(case.get("unfamiliar")), "baseline": None, "runs": []}
        for case in cases.CASES
    }
    original = tools.DB_PATH
    try:
        with tempfile.TemporaryDirectory() as folder:
            tools.DB_PATH = Path(folder) / "eval.db"
            for number in range(runs):
                seed.build(tools.DB_PATH, cases)  # 회차마다 새 DB: 앞 회차의 기록이 남지 않는다
                for case in cases.CASES:
                    invoice_id = case["invoices"][0][0]
                    if number == 0:
                        results[case["case"]]["baseline"] = baseline(invoice_id, settings)
                    decided_by, result = run.process(invoice_id, settings, client)
                    results[case["case"]]["runs"].append({"decided_by": decided_by, **result})
                    print(".", end="", flush=True)
                print(f" {number + 1}회차 끝")
    finally:
        tools.DB_PATH = original
    return results


def rate(hits):
    return 100 * sum(hits) / len(hits) if hits else None


def summarize(results, runs):
    """화면에 낼 줄들을 돌려준다. 사례 내용은 담지 않는다."""

    def row(label, items):
        base = rate([item["baseline"] == item["expected"] for item in items])
        per_run = [rate([item["runs"][n]["decision"] == item["expected"] for item in items]) for n in range(runs)]
        spread = statistics.stdev(per_run) if runs > 1 else 0.0
        return f"{label:<24}{len(items):>4}{base:>9.1f}%{statistics.mean(per_run):>11.1f}% ± {spread:.1f}"

    items = list(results.values())
    lines = [f"{'유형':<24}{'건수':>4}{'기준선':>8}{'규칙+에이전트 (평균 ± 표준편차)':>26}"]
    for kind in dict.fromkeys(item["type"] for item in items):
        lines.append(row(kind, [item for item in items if item["type"] == kind]))
    lines.append(row("전체", items))
    for label, chosen in (("정답이 넘기기인 사례", [i for i in items if i["expected"] == "escalate"]),
                          ("낯선 유형으로 표시한 사례", [i for i in items if i["unfamiliar"]])):
        if chosen:
            escalated = [run_["decision"] == "escalate" for item in chosen for run_ in item["runs"]]
            lines.append(f"{label} {len(chosen)}건을 담당자에게 넘긴 비율: {rate(escalated):.1f}% (기준선 "
                         f"{rate([item['baseline'] == 'escalate' for item in chosen]):.1f}%)")
    unstable = sum(len({run_["decision"] for run_ in item["runs"]}) > 1 for item in items)
    lines.append(f"{runs}회 결과가 서로 달랐던 사례: {unstable}건")
    by_agent = [run_["decision"] == item["expected"] for item in items for run_ in item["runs"] if run_["decided_by"] == "agent"]
    if by_agent:
        lines.append(f"에이전트가 결정한 건만 본 일치율: {rate(by_agent):.1f}% ({len(by_agent)}건)")
    return lines


def main():
    parser = argparse.ArgumentParser(description="사례 파일을 여러 번 돌려 결정값을 정답과 비교한다.")
    parser.add_argument("cases", help="사례 모듈 이름. 예: dev_cases, eval_cases")
    parser.add_argument("--runs", type=int, default=3, help="반복 횟수 (기본 3)")
    parser.add_argument("--check", action="store_true", help="모델 없이 형식과 규칙 단계만 확인")
    args = parser.parse_args()
    try:
        cases = importlib.import_module(args.cases.removesuffix(".py"))
    except ModuleNotFoundError:
        sys.exit(f"{args.cases}.py 파일이 이 폴더에 없습니다.")
    if args.check:
        try:
            print("\n".join(check_only(cases)))
        except ValueError as error:
            sys.exit(str(error))
        return
    print(f"평가: {args.cases}, 사례 {len(cases.CASES)}건 × {args.runs}회, 모델 {agent.MODEL}, 지시문 {prompt_version()}")
    try:
        results = evaluate(cases, args.runs)
    except ValueError as error:
        sys.exit(str(error))
    except anthropic.APIError as error:
        # shortcut: 중간에 끊기면 그때까지의 결과를 버린다. 사례가 많아져 재실행 비용이 커지면 회차별로 저장할 것.
        sys.exit(f"\nAPI 오류로 평가를 중단했습니다. 결과는 저장되지 않았습니다: {error}")
    lines = summarize(results, args.runs)
    print("\n".join(lines))
    folder = HERE / "eval_results"
    folder.mkdir(exist_ok=True)
    path = folder / f"{args.cases}-{datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps({"cases": args.cases, "runs": args.runs, "model": agent.MODEL,
                                "prompt_version": prompt_version(), "settings": rules.load_settings(), "summary": lines, "results": results},
                               ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"사례별 결과: eval_results/{path.name}")


if __name__ == "__main__":
    main()
