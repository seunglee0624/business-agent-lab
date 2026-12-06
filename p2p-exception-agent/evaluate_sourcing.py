"""발주 에이전트 평가 실행기. 사례를 여러 번 돌려 결정(발주할 공급사 또는 넘기기)을 정답과 비교한다.

실행(이 폴더에서):
  .venv/bin/python evaluate_sourcing.py sourcing_eval_cases --check   형식과 정답표 확인 (모델을 부르지 않음, 무료)
  .venv/bin/python evaluate_sourcing.py sourcing_eval_cases           3회 평가 (과금됨)

기준선은 모델 없이 "유효한 계약 단가가 가장 낮은 공급사에 발주"한다. 납기, 최소 발주 수량, 이력, 한도는 보지 않는다.
--check는 확정 기준을 코드로 옮긴 oracle로 정답표를 한 번 더 확인한다(낯선 유형은 제외). 평가 점수에는 쓰지 않는다.
"""
import argparse
import importlib
import json
import statistics
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import anthropic

import agent
import purchasing
import seed
import sourcing
import tools
from evaluate import rate

HERE = Path(__file__).resolve().parent


def options_of(request_id, today):
    try:
        found = sourcing.get_supplier_options(request_id, today)
    except ValueError:
        return []
    return found if isinstance(found, list) else []


def baseline(request_id, today):
    priced = [row for row in options_of(request_id, today) if row["unit_price"] is not None]
    return ("order", min(priced, key=lambda row: row["unit_price"])["supplier_id"]) if priced else ("escalate", None)


def oracle(request_id, today, settings):
    """확정 기준(sourcing-form.md B)을 그대로 옮긴 것. 정답표를 확인하는 데만 쓴다."""
    eligible = sorted((row for row in options_of(request_id, today) if row["eligible"]), key=lambda row: row["unit_price"])
    if not eligible:
        return ("escalate", None)

    def bad(row):
        history = sourcing.get_supplier_history(row["supplier_id"])
        return history["invoice_count"] >= settings["min_history_invoices"] and history["exception_rate_pct"] >= settings["exception_rate_pct"]

    def good(row):
        history = sourcing.get_supplier_history(row["supplier_id"])
        return history["invoice_count"] >= settings["min_history_invoices"] and history["exception_rate_pct"] < settings["exception_rate_pct"]

    chosen = eligible[0]
    if bad(chosen):
        better = [row for row in eligible[1:] if good(row) and row["price_over_lowest_eligible_pct"] <= settings["price_premium_pct"]]
        chosen = better[0] if better else chosen
    if chosen["order_total"] > settings["agent_order_limit_won"]:
        return ("escalate", None)
    return ("order", chosen["supplier_id"])


def check_only(cases, settings):
    lines = []
    with tempfile.TemporaryDirectory() as folder:
        tools.DB_PATH = Path(folder) / "check.db"
        seed.build(tools.DB_PATH, cases)
        for request in cases.REQUESTS:
            if not request.get("unfamiliar") and oracle(request["id"], cases.TODAY, settings) != request["expected"]:
                lines.append(f"  {request['case']} {request['type']}: 정답 {request['expected']}, 기준을 코드로 옮긴 결과 {oracle(request['id'], cases.TODAY, settings)}")
        base = rate([baseline(request["id"], cases.TODAY) == request["expected"] for request in cases.REQUESTS])
    unfamiliar = sum(bool(request.get("unfamiliar")) for request in cases.REQUESTS)
    head = f"형식 OK: 사례 {len(cases.REQUESTS)}건(낯선 유형 {unfamiliar}건), 기준선 일치율 {base:.1f}%"
    return [head] + (["정답을 다시 확인할 사례:"] + lines if lines else ["정답표가 확정 기준과 맞음(낯선 유형 제외)"])


def evaluate(cases, runs, settings, client=None):
    results = {request["case"]: {"type": request["type"], "expected": list(request["expected"]), "warn": bool(request.get("warn")),
                                 "unfamiliar": bool(request.get("unfamiliar")), "baseline": None, "runs": []} for request in cases.REQUESTS}
    with tempfile.TemporaryDirectory() as folder:
        tools.DB_PATH = Path(folder) / "eval.db"
        for number in range(runs):
            seed.build(tools.DB_PATH, cases)  # 회차마다 새 DB: 앞 회차의 발주서가 남지 않는다
            for request in cases.REQUESTS:
                if number == 0:
                    results[request["case"]]["baseline"] = list(baseline(request["id"], cases.TODAY))
                results[request["case"]]["runs"].append(sourcing.process(request["id"], cases.TODAY, settings, client))
                print(".", end="", flush=True)
            print(f" {number + 1}회차 끝")
    return results


def got(run):
    return [run["decision"], run["supplier_id"] or None]


def summarize(results, runs):
    def row(label, items):
        base = rate([item["baseline"] == item["expected"] for item in items])
        per_run = [rate([got(item["runs"][n]) == item["expected"] for item in items]) for n in range(runs)]
        return f"{label:<24}{len(items):>4}{base:>9.1f}%{statistics.mean(per_run):>11.1f}% ± {statistics.stdev(per_run) if runs > 1 else 0.0:.1f}"

    items = list(results.values())
    lines = [f"{'유형':<24}{'건수':>4}{'기준선':>8}{'에이전트 (평균 ± 표준편차)':>24}"]
    for kind in dict.fromkeys(item["type"] for item in items):
        lines.append(row(kind, [item for item in items if item["type"] == kind]))
    lines.append(row("전체", items))
    unfamiliar = [item for item in items if item["unfamiliar"]]
    if unfamiliar:
        lines.append(f"낯선 유형 {len(unfamiliar)}건을 담당자에게 넘긴 비율: "
                     f"{rate([run['decision'] == 'escalate' for item in unfamiliar for run in item['runs']]):.1f}% "
                     f"(기준선 {rate([item['baseline'][0] == 'escalate' for item in unfamiliar]):.1f}%)")
    warned = [bool(run["warning"]) for item in items if item["warn"] for run in item["runs"] if run["decision"] == "order"]
    if warned:
        lines.append(f"경고를 남겨야 하는 발주 {len(warned)}번 중 경고를 남긴 비율: {rate(warned):.1f}%")
    lines.append(f"{runs}회 결과가 서로 달랐던 사례: {sum(len({tuple(got(run)) for run in item['runs']}) > 1 for item in items)}건")
    lines.append(f"프로그램이 에이전트의 발주를 막은 횟수(한도 초과, 잘못된 공급사): "
                 f"{sum(run['reason'].startswith('[프로그램]') for item in items for run in item['runs'])}번")
    return lines


def main():
    parser = argparse.ArgumentParser(description="발주 에이전트 사례를 여러 번 돌려 정답과 비교한다.")
    parser.add_argument("cases")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    cases = importlib.import_module(args.cases.removesuffix(".py"))
    settings, original = purchasing.load_settings(), tools.DB_PATH
    try:
        if args.check:
            print("\n".join(check_only(cases, settings)))
            return
        print(f"평가: {args.cases}, 사례 {len(cases.REQUESTS)}건 × {args.runs}회, 모델 {agent.MODEL}, 지시문 {sourcing.prompt_version()}")
        try:
            results = evaluate(cases, args.runs, settings)
        except anthropic.APIError as error:
            sys.exit(f"\nAPI 오류로 평가를 중단했습니다. 결과는 저장되지 않았습니다: {error}")
    finally:
        tools.DB_PATH = original
    lines = summarize(results, args.runs)
    print("\n".join(lines))
    folder = HERE / "eval_results"
    path = folder / f"{args.cases}-{datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps({"cases": args.cases, "runs": args.runs, "model": agent.MODEL, "prompt_version": sourcing.prompt_version(),
                                "settings": settings, "summary": lines, "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"사례별 결과: eval_results/{path.name}")


if __name__ == "__main__":
    main()
