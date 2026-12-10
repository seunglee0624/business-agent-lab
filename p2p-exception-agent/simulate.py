"""구매–지급 한 바퀴를 하루씩 돌리는 시뮬레이션. 가정 위의 실험이지 실제 회사의 전망이 아니다.

질문: 발주를 에이전트에게 맡기면, 가장 싼 곳에 발주하는 규칙과 비교해 DAYS일 뒤 결과가 어떻게 달라지는가.
조건(SCENARIOS)마다 두 발주 방식을 같은 난수로 REPEATS번 돌린다. 임시 DB에서 돌고 p2p.db는 건드리지 않는다.

매일: 입고 → 재고 사용 → 공급사 송장 도착(가끔 오류) → 규칙·조사 에이전트 → 재고 점검 → 발주.
시뮬레이터가 대신하는 것: 공급사(납품, 송장, 문의 사흘 뒤 정정 송장), 담당자(넘어온 건을 사실대로 처리, 사람 손으로 셈),
입고가 끝난 발주서 닫기. 송장 오류는 시뮬레이터가 심으므로 맞는 결정을 안다.

실행(이 폴더에서):
  .venv/bin/python simulate.py --dry   모델 없이: 에이전트 자리에 확정 기준을 코드로 옮긴 것을 넣는다. 무료.
  .venv/bin/python simulate.py         실제 에이전트. 과금.
"""
import json
import random
import sqlite3
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import mean, pstdev

import agent
import purchasing
import rules
import run
import seed
import sim_data
import sourcing
import tools
from evaluate_sourcing import baseline as cheapest_choice
from evaluate_sourcing import oracle as criteria_choice

SEED = 20261210
START = date(2026, 12, 1)
DAYS, REPEATS = 30, 3
REPLY_DAYS = 3        # 공급사 문의 뒤 정정 송장이 오기까지
DELAY = (0.1, 2)      # 납품이 늦을 확률과 늦는 일수. 모든 공급사에 같다.
ERRORS = ("price", "over", "dup")  # 단가 5% 높게 청구, 덜 납품하고 발주 수량대로 청구, 같은 청구를 한 번 더 보냄
HISTORIC = {supplier: asked / (ok + asked) for supplier, ok, asked in sim_data.HISTORY}
# 조건: 공급사가 앞으로 송장 오류를 낼 확률
SCENARIOS = {
    "기본": HISTORIC,                                                                       # 과거 이력 그대로
    "공급사 오류 증가": {s: min(r * 1.5, 0.9) if r >= 0.3 else r for s, r in HISTORIC.items()},  # 이력이 나쁜 곳이 더 나빠진다
    "이력과 무관": dict.fromkeys(HISTORIC, 0.25),                                           # 반대 조건: 이력이 미래를 말해 주지 않는다
}
ARMS = ("에이전트", "가장 싼 곳")
RESULTS = Path(__file__).resolve().parent / "sim_results"


def write(sql, *args):
    with closing(sqlite3.connect(tools.DB_PATH)) as db, db:
        return db.execute(sql, args).lastrowid


class Run:
    """한 번의 실행. dry면 에이전트 자리에 기준을 코드로 옮긴 것을 넣는다."""

    def __init__(self, scenario, arm, repeat, dry, days=DAYS):
        self.rates, self.arm, self.repeat, self.dry, self.days = SCENARIOS[scenario], arm, repeat, dry, days
        self.settings, self.buying = rules.load_settings(), purchasing.load_settings()
        self.due = []         # (날짜, 순번, 할 일, 인자)
        self.orders = {}      # 품목별 발주 횟수: 난수를 두 방식이 같이 쓰게 하는 열쇠
        self.count = 0
        self.m = dict.fromkeys(("stockout_days", "unmet", "orders", "purchase_cost", "invoices", "exception_invoices", "human_touches",
                                "wrong_decisions", "overpaid", "sourcing_calls", "invoice_calls", "warnings"), 0)
        self.picked, self.wait, self.stock = {}, [], {item: [] for item in sim_data.PLAN}
        self.events = []      # 발주와 송장 한 건씩의 기록: 화면에서 숫자를 눌렀을 때 보여 준다

    def draw(self, *key):
        """방식과 상관없이 같은 (반복, 열쇠)면 같은 값. 두 방식의 차이가 운이 아니라 결정에서 나오게 한다."""
        return random.Random(repr((SEED, self.repeat) + key)).random()

    def later(self, day, job, *args):
        self.count += 1
        self.due.append((day, self.count, job, args))

    # 하루 ------------------------------------------------------------------
    def play(self):
        for offset in range(self.days):
            self.today = START + timedelta(days=offset)
            for entry in sorted(e for e in self.due if e[0] <= self.today):   # 순번대로: 하루 안에 생긴 일은 다음 날로
                self.due.remove(entry)
                entry[2](*entry[3])
            self.consume(offset)
            for request_id in purchasing.create_requests(self.today, self.buying):
                self.source(request_id)
        self.m["avg_days_to_approve"] = round(mean(self.wait), 2) if self.wait else None
        return {"metrics": self.m, "picked": self.picked, "stock": self.stock, "events": self.events}

    def consume(self, offset):
        for item, (usage, *_) in sim_data.PLAN.items():
            want = round(usage * (0.8 + 0.4 * self.draw("use", offset, item)))
            have = tools._rows("SELECT on_hand FROM stock WHERE item_id = ?", item)[0]["on_hand"]
            write("UPDATE stock SET on_hand = ? WHERE item_id = ?", max(have - want, 0), item)
            self.m["unmet"] += max(want - have, 0)
            self.m["stockout_days"] += want > have
            self.stock[item].append(max(have - want, 0))

    # 발주 ------------------------------------------------------------------
    def source(self, request_id):
        day = self.today.isoformat()
        if self.arm == "가장 싼 곳":
            decision, supplier = cheapest_choice(request_id, day)
            note = ["rule", "", ""]
        elif self.dry:
            self.m["sourcing_calls"] += 1
            decision, supplier = criteria_choice(request_id, day, self.buying)
            note = ["agent", "시뮬레이션(모델 없음)", ""]
        else:
            self.m["sourcing_calls"] += 1
            result = sourcing.process(request_id, day, self.buying)
            decision, supplier = result["decision"], result["supplier_id"]
            self.m["warnings"] += bool(result.get("warning")) and decision == "order"
            note = ["agent", result["reason"], result.get("warning", "")]
        if decision == "order" and not (self.arm == "에이전트" and not self.dry):   # 실제 에이전트는 sourcing.process가 이미 발주했다
            sourcing.place_order(request_id, supplier, day)
        if decision != "order":   # 담당자: 계약 단가가 있는 가장 싼 곳에 발주한다
            self.m["human_touches"] += 1
            note[0] = "human"
            supplier = cheapest_choice(request_id, day)[1]
            if supplier is None:
                return write("UPDATE purchase_requests SET status = 'cancelled' WHERE id = ?", request_id)
            if sourcing._request(request_id)["status"] == "open":
                write("UPDATE purchase_requests SET status = 'escalated' WHERE id = ?", request_id)
            sourcing.review(request_id, "order", supplier, "시뮬레이션의 담당자: 가장 싼 공급사에 발주", day)
        self.ordered(request_id, supplier, note)

    def ordered(self, request_id, supplier, note):
        line = tools._rows("""SELECT pl.id, pl.po_id, pl.item_id, pl.qty, pl.unit_price FROM po_lines pl
                              JOIN purchase_requests pr ON pr.po_id = pl.po_id WHERE pr.id = ?""", request_id)[0]
        item = line["item_id"]
        nth = self.orders[item] = self.orders.get(item, 0) + 1
        self.m["orders"] += 1
        self.m["purchase_cost"] += line["qty"] * line["unit_price"]
        self.picked[supplier] = self.picked.get(supplier, 0) + 1
        error = ERRORS[int(self.draw("kind", item, nth) * len(ERRORS))] if self.draw("error", item, nth) < self.rates[supplier] else None
        lead = next(days for s, i, days, _ in sim_data.SUPPLIER_ITEMS if (s, i) == (supplier, item))
        late = DELAY[1] if self.draw("late", item, nth) < DELAY[0] else 0
        self.events.append({"type": "order", "day": self.today.isoformat(), "po": line["po_id"], "item": item, "supplier": supplier, "qty": line["qty"],
                            "unit_price": line["unit_price"], "by": note[0], "reason": note[1], "warning": note[2], "planted": error, "late": late})
        self.later(self.today + timedelta(days=lead + late), self.deliver, line, supplier, error)

    def deliver(self, line, supplier, error):
        got = round(line["qty"] * 0.92) if error == "over" else line["qty"]
        purchasing.receive(line["id"], self.today.isoformat(), got)
        write("UPDATE purchase_orders SET status = 'closed' WHERE id = ?", line["po_id"])   # 납품은 한 번이고 그것으로 끝이다
        right = (got, line["unit_price"])
        billed = {"price": (got, round(line["unit_price"] * 1.05)), "over": (line["qty"], line["unit_price"])}.get(error, right)
        tomorrow = self.today + timedelta(days=1)
        self.later(tomorrow, self.invoice, line, supplier, billed, right, error in ("price", "over"), tomorrow)
        if error == "dup":
            self.later(tomorrow + timedelta(days=1), self.invoice, line, supplier, right, None, True, tomorrow + timedelta(days=1))

    # 송장 ------------------------------------------------------------------
    def invoice(self, line, supplier, billed, right, wrong, first_day):
        """송장 한 건이 도착해 처리된다. right는 맞는 (수량, 단가), 중복 청구면 None(낼 것이 없다)."""
        self.m["invoices"] += 1
        invoice_id = purchasing.register_invoice(line["po_id"], f"{supplier}-SIM-{self.m['invoices']:03d}", self.today.isoformat(), [(line["id"], *billed)])
        verdict = rules.check(invoice_id, self.settings)
        if verdict["result"] != "agent" or not self.dry:
            self.m["invoice_calls"] += verdict["result"] == "agent"
            decided_by, result = run.process(invoice_id, self.settings)
            decision = result["decision"]
        else:   # dry: 조사 에이전트 자리에 맞는 결정을 넣는다
            self.m["invoice_calls"] += 1
            decided_by, decision = "agent", "ask_supplier" if wrong else "approve"
            agent.record(invoice_id, {"decision": decision, "reason": "시뮬레이션(모델 없음)", "supplier_message": "", "tool_calls": []})
        self.m["exception_invoices"] += decided_by == "agent"
        self.m["wrong_decisions"] += decision != ("ask_supplier" if wrong else "approve")
        event = {"type": "invoice", "day": self.today.isoformat(), "id": invoice_id, "po": line["po_id"], "item": line["item_id"], "supplier": supplier,
                 "qty": billed[0], "unit_price": billed[1], "truth": ("dup" if right is None else "price" if billed[1] != right[1] else "over") if wrong else None,
                 "by": decided_by, "decision": decision, "correct": decision == ("ask_supplier" if wrong else "approve"), "human": False, "wait": None,
                 "reason": "시뮬레이션(모델 없음)" if self.dry and decided_by == "agent" else result["reason"],
                 "message": "" if self.dry and decided_by == "agent" else result["supplier_message"]}
        self.events.append(event)
        if decision in ("escalate", "hold") or (decision == "ask_supplier" and not wrong):   # 담당자가 사실대로 정한다
            self.m["human_touches"] += 1
            event["human"] = True
            decision = "ask_supplier" if wrong else "approve"
            agent.record(invoice_id, {"decision": "reject" if wrong else "approve", "reason": "시뮬레이션의 담당자", "supplier_message": "", "tool_calls": []}, "human")
        if decision == "approve":
            self.m["overpaid"] += (billed[0] * billed[1] - (right[0] * right[1] if right else 0)) if wrong else 0
            self.wait.append((self.today - first_day).days)
            event["wait"] = (self.today - first_day).days
        else:   # 공급사가 송장을 거두고, 낼 것이 있으면 정정 송장을 다시 보낸다
            write("UPDATE invoices SET status = 'rejected' WHERE id = ?", invoice_id)
            if right:
                self.later(self.today + timedelta(days=REPLY_DAYS), self.invoice, line, supplier, right, right, False, first_day)


def play(scenario, arm, repeat, dry, days=DAYS):
    original = tools.DB_PATH
    try:
        with tempfile.TemporaryDirectory() as folder:
            tools.DB_PATH = Path(folder) / "sim.db"
            seed.build(tools.DB_PATH, sim_data)
            return Run(scenario, arm, repeat, dry, days).play()
    finally:
        tools.DB_PATH = original


SHOW = [("stockout_days", "재고가 바닥난 품목·일"), ("purchase_cost", "구매 금액(원)"), ("orders", "발주 건수"), ("exception_invoices", "예외 송장"),
        ("human_touches", "사람 손이 간 횟수"), ("avg_days_to_approve", "승인까지 평균 일수"), ("wrong_decisions", "틀린 송장 결정"), ("overpaid", "잘못 승인한 금액(원)"),
        ("sourcing_calls", "발주 에이전트 호출"), ("invoice_calls", "조사 에이전트 호출")]


def report(runs):
    for scenario in SCENARIOS:
        print(f"\n[{scenario}] 공급사 오류율: " + ", ".join(f"{s} {r:.0%}" for s, r in SCENARIOS[scenario].items()))
        print(f"{'':24}" + "".join(f"{arm:>24}" for arm in ARMS))
        for key, label in SHOW:
            cells = []
            for arm in ARMS:
                values = [r["metrics"][key] for r in runs if (r["scenario"], r["arm"]) == (scenario, arm) and r["metrics"][key] is not None]
                cells.append(f"{mean(values):,.1f} ± {pstdev(values):,.1f}" if values else "-")
            print(f"{label:<24}" + "".join(f"{cell:>24}" for cell in cells))
        for arm in ARMS:
            picked = {}
            for r in runs:
                if (r["scenario"], r["arm"]) == (scenario, arm):
                    for supplier, n in r["picked"].items():
                        picked[supplier] = picked.get(supplier, 0) + n
            print(f"  {arm}의 발주처: " + ", ".join(f"{s} {n}" for s, n in sorted(picked.items())))


def main():
    dry = sys.argv[1:] == ["--dry"]
    if sys.argv[1:] not in ([], ["--dry"]):
        sys.exit(__doc__)
    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / f"sim-{'dry-' if dry else ''}{datetime.now():%Y%m%d-%H%M%S}.json"
    runs, failed = [], []
    todo = [(scenario, arm, repeat) for scenario in SCENARIOS for repeat in range(1, REPEATS + 1) for arm in ARMS]
    # 실행마다 임시 DB가 따로라 서로 섞이지 않는다. 프로세스 넷으로 나눠 돌린다(하나씩 돌리면 두 시간쯤 걸린다).
    with ProcessPoolExecutor(max_workers=4) as pool:
        jobs = {pool.submit(play, scenario, arm, repeat, dry): (scenario, arm, repeat) for scenario, arm, repeat in todo}
        for job in as_completed(jobs):
            scenario, arm, repeat = jobs[job]
            try:
                result = job.result()
            except Exception as error:  # noqa: BLE001  실행 하나가 실패해도 나머지 결과는 저장한다
                failed.append((scenario, arm, repeat))
                print(f"{scenario} / {arm} / {repeat}회차 실패: {type(error).__name__}: {error}", flush=True)
                continue
            runs.append({"scenario": scenario, "arm": arm, "repeat": repeat, **result})
            runs.sort(key=lambda r: todo.index((r["scenario"], r["arm"], r["repeat"])))
            path.write_text(json.dumps({   # 실행 하나가 끝날 때마다 저장: 중간에 끊겨도 잃지 않는다
                "dry": dry, "seed": SEED, "start": START.isoformat(), "days": DAYS, "repeats": REPEATS, "model": None if dry else agent.MODEL,
                "scenarios": SCENARIOS, "plan": sim_data.PLAN, "prompts": [run_prompt(), sourcing.prompt_version()], "runs": runs,
            }, ensure_ascii=False), encoding="utf-8")
            print(f"{scenario} / {arm} / {repeat}회차 끝", flush=True)
    if failed:
        print(f"\n실패한 실행 {len(failed)}개: {failed}. 아래 표는 끝난 실행만으로 낸 것이다.")
    report(runs)
    calls = sum(r["metrics"]["sourcing_calls"] + r["metrics"]["invoice_calls"] for r in runs)
    print(f"\n에이전트 호출 합계: {calls}회{' (모델 없이 센 값)' if dry else ''}\n결과: {path}")


def run_prompt():
    import evaluate
    return evaluate.prompt_version()


if __name__ == "__main__":
    main()
