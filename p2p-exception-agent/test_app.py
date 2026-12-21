"""현황 화면 점검. 모델을 부르지 않는다. 실행: .venv/bin/python test_app.py"""
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS

import app
import dev_cases
import purchasing
import rules
import seed
import tools

settings = rules.load_settings()


def fake(decision):
    submit = NS(type="tool_use", id="1", name="submit_decision", input={"decision": decision, "reason": "가짜 <b>근거</b>", "supplier_message": ""})
    lookup = NS(type="tool_use", id="0", name="get_receipts", input={"po_id": "PO-1005"})
    replies = iter([NS(stop_reason="tool_use", content=[lookup]), NS(stop_reason="tool_use", content=[submit])] * 20)
    return NS(messages=NS(create=lambda **request: next(replies)))


def raises(function, *args):
    try:
        function(*args)
    except ValueError:
        return True
    return False


original = tools.DB_PATH
with tempfile.TemporaryDirectory() as folder:
    tools.DB_PATH = Path(folder) / "test.db"
    seed.build(tools.DB_PATH)
    case = {c["case"]: c for c in dev_cases.CASES}
    held, normal = case["D05"]["invoices"][0][0], case["D01"]["invoices"][0][0]

    data = json.loads(app.page_dashboard().split('id="data">')[1].split("</script>")[0])   # 대시보드가 받는 줄이 DB와 맞는다
    assert {(row["id"], row["state"], row["amount"]) for row in data["rows"]} == {(row["id"], str(row["state"]), row["total_amount"]) for row in app.invoices()}
    assert {row["id"]: row["due"] for row in data["rows"] if row["due"]} == {row["id"]: row["due"].isoformat() for row in app.purchasing.payment_schedule()}
    assert "미처리 송장 모두 처리" in app.page_work() and "보류 중 (입고를 기다림)" not in app.page_work()   # 빈 묶음은 제목도 나오지 않는다
    app.process(normal, settings)                       # 정상 건: 규칙이 승인, 모델을 부르지 않는다
    assert app.state_of(normal) == "approve" and raises(app.process, normal, settings)

    app.run.process(held, settings, fake("hold"))       # 보류로 만든다
    assert app.state_of(held) == "hold"
    assert raises(app.review, held, "approve", "사유")    # 담당자 대기가 아니면 검토할 수 없다

    # 남은 수량이 입고되면 보류 송장을 다시 검사하고, 서류가 맞으므로 규칙이 승인한다
    line = tools.get_invoice(held)["lines"][0]
    short = line["qty"] - sum(r["qty"] for r in tools.get_receipts(line["po_id"]))
    assert short > 0 and raises(app.add_receipt, line["po_line_id"], "2026-13-01", short, settings)
    assert raises(app.add_receipt, line["po_line_id"], "2026-12-01", 0, settings)
    assert app.add_receipt(line["po_line_id"], "2026-12-01", short, settings) == ([held], [])
    assert app.state_of(held) == "approve"

    # 담당자 처리함: 넘어온 건을 사유와 함께 반려한다
    limit = case["D10"]["invoices"][0][0]
    app.run.process(limit, settings, fake("escalate"))
    assert raises(app.review, limit, "approve", " ") and raises(app.review, limit, "hold", "사유")
    app.review(limit, "reject", "한도 초과, 분할 청구 요청")
    assert app.state_of(limit) == "reject" and raises(app.review, limit, "approve", "다시")
    # 반려 뒤 공급사가 같은 번호로 정정 송장을 다시 보내도 중복으로 걸리지 않는다
    old = tools.get_invoice(limit)
    assert old["status"] == "rejected"
    again = purchasing.register_invoice(old["lines"][0]["po_id"], old["invoice_no"], old["invoice_date"],
                                        [(line["po_line_id"], line["qty"], line["unit_price"]) for line in old["lines"]])
    assert "duplicate" not in rules.check(again, settings)["kinds"]
    assert limit not in [each["id"] for each in tools.get_past_invoices(old["supplier_id"])]  # 에이전트의 조회에도 나오지 않는다

    # 공급사 문의 중인 건은 답을 받은 뒤 담당자가 닫는다. 닫으면 정정 송장이 중복으로 걸리지 않는다
    asked = case["D06"]["invoices"][0][0]
    app.run.process(asked, settings, fake("ask_supplier"))
    assert "공급사 답을 받은 뒤 닫기" in app.page_invoice(asked)
    app.review(asked, "reject", "공급사가 정정 송장을 다시 보내기로 함")
    assert tools.get_invoice(asked)["status"] == "rejected"

    # 입고 마감: 발주서를 닫고 보류 송장을 다시 처리한다. 에이전트 호출이 실패해도 마감은 남고 송장은 보류로 남는다
    waiting = next(row["id"] for row in app.invoices() if row["state"] is None
                   and tools.get_purchase_order(tools.get_invoice(row["id"])["lines"][0]["po_id"])["status"] == "open")
    po = tools.get_invoice(waiting)["lines"][0]["po_id"]
    app.run.process(waiting, settings, fake("hold"))
    assert "입고 마감" in app.page_order(po) and "다시 처리" in app.page_invoice(waiting)
    real = app.run.process
    app.run.process = lambda *args: 1 / 0
    assert app.close_order(po, settings) == ([], [waiting]) and app.state_of(waiting) == "hold"
    app.run.process = real
    assert tools.get_purchase_order(po)["status"] == "closed" and "입고 마감" not in app.page_order(po) and raises(app.close_order, po, settings)
    app.process(waiting, settings, fake("ask_supplier"))    # 보류는 다시 처리할 수 있다
    assert app.state_of(waiting) != "hold" and "실패해 보류로" in app.reprocessed([], [waiting])

    page = app.page_invoice(held)
    assert "가짜 &lt;b&gt;근거&lt;/b&gt;" in page and "<b>근거</b>" not in page  # 모델이 쓴 글은 그대로 넣지 않는다
    assert "조회한 자료 1건" in page and "공급사별 예외 비율" in app.page_dashboard() and "담당자" in app.page_invoice(limit)
    assert raises(app.page_invoice, "INV-없음")
    index = app.page_work()                            # 재고, 지급 예정이 첫 화면에 나온다
    assert "재고 점검" in index and "지급 예정일" in index and ">부족<" in index

    # 구매 요청 → 발주 에이전트(가짜) → 담당자 발주 → 발주서 화면 → 송장 등록
    def buyer(decision, supplier):
        answer = {"decision": decision, "supplier_id": supplier, "reason": "가짜", "warning": "이력 <i>경고</i>" if supplier else ""}
        lookup = NS(type="tool_use", id="0", name="get_supplier_history", input={"supplier_id": "S01"})
        replies = iter([NS(stop_reason="tool_use", content=[lookup]),
                        NS(stop_reason="tool_use", content=[NS(type="tool_use", id="1", name="submit_order_decision", input=answer)])])
        return NS(messages=NS(create=lambda **request: next(replies)))

    bolt, steel = purchasing.create_requests(app.date.today(), purchasing.load_settings())
    page = app.page_request(bolt)
    assert "발주 에이전트에 맡기기" in page and "후보" in page and "PR-" in app.page_work()
    assert app.source(bolt, buyer("order", "S01"))["decision"] == "order" and raises(app.source, bolt)   # 두 번 맡길 수 없다
    page = app.page_request(bolt)
    assert "발주함" in page and "이력 &lt;i&gt;경고&lt;/i&gt;" in page and "조회한 자료 1건" in page and "맡기기" not in page
    app.source(steel, buyer("escalate", ""))
    assert "구매 담당자 결정" in app.page_request(steel) and "넘어온 구매 요청" in app.page_work()
    app.sourcing.review(steel, "order", "S03", "일정 조정", app.date.today().isoformat())
    assert raises(app.page_request, "999") and raises(app.page_request, "x") and raises(app.page_order, "PO-없음")

    po = f"PO-R{bolt:03d}"
    line = tools.get_purchase_order(po)["lines"][0]["po_line_id"]
    assert "송장 등록" in app.page_order(po) and po in app.page_work()                # 열린 발주서 목록에 나온다
    assert raises(app.register, po, "A-1", "2026-12-20", {}) and raises(app.register, po, "A-1", "2026-12-20", {f"qty_{line}": "-3", f"price_{line}": "120"})
    assert raises(app.register, po, "A-1", "12/20", {f"qty_{line}": "10", f"price_{line}": "120"})
    assert raises(app.register, po, "A-1", "2026-12-20", {f"qty_{line}": "10", f"price_{line}": "0"})    # 단가 0원은 받지 않는다
    new = app.register(po, "A-1", "2026-12-20", {f"qty_{line}": "5000", f"price_{line}": "120"})
    assert new in app.page_order(po) and app.state_of(new) is None and po in app.page_invoice(new)

    # 실제 서버로 주고받기: 오류가 나도 응답이 끊기지 않고, 양식을 처리한 뒤에는 화면으로 돌려보낸다
    import threading
    import urllib.error
    import urllib.parse
    import urllib.request

    def broken(**request):
        raise RuntimeError("연결 끊김")

    app.Handler.settings, app.Handler.client = settings, NS(messages=NS(create=broken))
    server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def call(path, **form):
        data = urllib.parse.urlencode(form).encode() if form else None
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}{path}", data, timeout=10) as reply:
                return reply.status, reply.url, reply.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, error.url, error.read().decode()

    assert call("/")[0] == 200 and call("/work")[0] == 200 and call("/simulation")[0] == 200 and call("/invoice/INV-none")[0] == 404
    real, app.page_invoice = app.PAGES["invoice"], None
    app.PAGES["invoice"] = lambda *args: 1 / 0
    assert call(f"/invoice/{new}")[0] == 500            # 예상 못 한 오류도 화면으로 답한다
    app.PAGES["invoice"] = app.page_invoice = real
    status, url, page = call("/process", invoice_id=new)  # 불일치 송장 + 모델 호출 실패
    assert status == 200 and f"/invoice/{new}?m=" in url and "에이전트 호출에 실패했습니다" in page and app.state_of(new) is None
    status, url, page = call("/process-all", x=1)       # 한 건이 실패해도 끝까지 가고 몇 건이 남았는지 알린다
    assert status == 200 and "그대로 남았습니다" in page and url.split("?")[0].endswith("/work")
    tried = []                                          # 잇달아 두 번 실패하면 남은 건을 더 부르지 않는다
    assert app.each_one([1, 2, 3, 4], lambda each: tried.append(each) or 1 / 0)[1].startswith(" 4건") and tried == [1, 2]
    assert app.each_one([1, 2, 3], lambda each: 1 / (each != 2)) == ([1, 1], " 1건은 처리하지 못해 그대로 남았습니다(ZeroDivisionError). 다시 누르면 남은 건만 처리합니다.")
    count = lambda: tools._rows("SELECT COUNT(*) AS n FROM receipts")[0]["n"]
    before = count()
    status, url, page = call("/receipt", po_id=po, po_line_id=line, received_date="2026-12-21", qty=10)
    assert "입고를 등록했습니다" in page and f"/order/{po}?m=" in url
    assert call(url.split(str(server.server_port))[1])[0] == 200 and count() == before + 1  # 새로 고침은 다시 등록하지 않는다
    assert "없는 발주서입니다: PO-none" in call("/close-order", po_id="PO-none")[2] and "없는 송장입니다" in call("/invoice/INV-none")[2]   # 도구의 영어 오류는 화면에서 우리말로
    assert call("/nowhere", x=1)[0] == 404 and "처리하지 못했습니다" in call("/receipt", po_id=po, qty="x")[2]
    page = call("/pay", as_of="2027-12-31")[2]            # 지급 실행: 승인된 건이 지급 완료가 되고, 두 번 지급되지 않는다
    assert "지급 처리했습니다" in page and "지급 내역" in page and app.state_of(normal) == "paid"
    assert "지급 예정인 송장이 없습니다" in call("/pay", as_of="2027-12-31")[2] and "처리하지 못했습니다" in call("/pay", as_of="x")[2]
    # 검토 에이전트: 조사 에이전트의 승인만 한 번 더 본다. 통과면 승인으로 남고, 넘기면 담당자 대기가 된다
    def approve_then(verdict):
        answer = NS(stop_reason="tool_use", content=[NS(type="tool_use", id="2", name="submit_review", input={"verdict": verdict, "reason": "맞대 봄"})])
        first = fake("approve").messages.create  # 조회 한 번, 승인 제출 한 번
        replies = iter([first(), first(), answer])
        return NS(messages=NS(create=lambda **request: next(replies)))
    left = [row["id"] for row in app.invoices() if row["state"] is None and rules.check(row["id"], settings)["result"] == "agent"
            and row["total_amount"] <= settings["agent_approve_limit_won"]][:2]
    for invoice_id, verdict, state in zip(left, ("pass", "escalate"), ("approve", "escalate"), strict=True):
        app.process(invoice_id, settings, approve_then(verdict))
        assert app.state_of(invoice_id) == state and "<b>검토 에이전트</b>" in app.page_invoice(invoice_id), (invoice_id, verdict)
    server.shutdown()
tools.DB_PATH = original

results = app.SIM_DIR                                   # 시뮬레이션 화면: 결과 없음, 일부만 끝난 결과
with tempfile.TemporaryDirectory() as folder:
    app.SIM_DIR = Path(folder)
    assert "저장된 결과가 없습니다" in app.page_simulation()
    metrics = {"exception_invoices": 2, "purchase_cost": 1000, "avg_days_to_approve": None, "sourcing_calls": 3, "invoice_calls": 2, "wrong_decisions": 0, "stockout_days": 1}
    one = lambda arm: {"scenario": "기본", "arm": arm, "repeat": 1, "metrics": metrics, "picked": {"S01": 3}, "stock": {"I01": [5, 0, 7]}}
    (app.SIM_DIR / "sim-dry-1.json").write_text(json.dumps({
        "dry": True, "seed": 1, "start": "2026-12-01", "days": 3, "repeats": 3, "model": None, "scenarios": {"기본": {"S01": 0.1}, "다른 조건": {"S01": 0.2}},
        "plan": {"I01": [1, 5, 4, 2]}, "runs": [one("에이전트"), one("가장 싼 곳")]}), encoding="utf-8")
    page = app.page_simulation()
    assert "한 건씩의 기록이 없습니다" in app.page_simulation(0, "exception_invoices")
    assert "<td>2일차</td>" in app.page_simulation(0, "stockout_days") and 'id="detail"' not in app.page_simulation(0, "없는것")
    assert "실행 2/12" in page and "모델 없이" in page and "다른 조건 (결과 없음)" in page and "<polyline" in page and "3건" in page and "같음" in page and page == app.page_simulation(1)
app.SIM_DIR = results

results = app.REVIEW_DIR                                # 검토 평가 화면: 결과 없음, 저장된 결과
with tempfile.TemporaryDirectory() as folder:
    app.REVIEW_DIR = Path(folder)
    (app.REVIEW_DIR / "review-1.json").write_text('{"items": []}', encoding="utf-8")   # 첫 평가의 모양은 건너뛴다
    assert "저장된 결과가 없습니다" in app.page_reviews()
    table = app.compare_table(["PO-1 A-1: 청구 단가 650원, 발주 단가 4200원 (차이 84.52%)", "PO-1 A-1: 청구 단가 650원, 발주일 기준 계약 단가 4200원 (차이 84.52%)",
                               "PO-1 B-2: 청구 수량 136, 입고 합계 120 (차이 11.76%)", "<b>다른 문장",
                               "PO-1 A-1: 같은 발주 품목을 청구한 다른 송장이 있음 (다른 송장의 청구 수량 합계 1153)"])
    assert table.count("<tr>") == 5 and "이미 1,153 청구" in table and "4,200원" in table and "발주·계약" in table and "120 <" in table and "&lt;b&gt;다른 문장" in table
    item = lambda group, *verdicts: {"id": group, "group": group, "type": "유형", "price_code": False, "wide_code": True, "findings": ["차이"], "reason": "<b>근거",
                                     "reviews": [{"verdict": each, "reason": "맞대 봄"} for each in verdicts]}
    (app.REVIEW_DIR / "review-2.json").write_text(json.dumps({"rounds": 3, "model": "m", "summary": ["줄"], "items": [
        item("올바른 승인", "pass", "escalate", "pass"), item("실제 잘못 승인", "escalate", "escalate", "pass")]}), encoding="utf-8")
    page = app.page_reviews()
    assert "0 / 1 / 0" in page and "1 / 1 / 0" in page and "잘못 막은 승인 1건" in page and "3회 중 2회 넘김" in page and "<b>근거" not in page
app.REVIEW_DIR = results

import simulate                                         # 실제 시뮬레이터가 남긴 기록으로 자세히 보기 화면을 만든다
runs = [{"scenario": "기본", "arm": arm, "repeat": 1, **simulate.play("기본", arm, 1, True, days=14)} for arm in simulate.ARMS]
with tempfile.TemporaryDirectory() as folder:
    app.SIM_DIR = Path(folder)
    (app.SIM_DIR / "sim-dry-2.json").write_text(json.dumps({"dry": True, "seed": 1, "start": "2026-12-01", "days": 14, "repeats": 1, "model": None,
        "scenarios": {"기본": simulate.SCENARIOS["기본"]}, "plan": simulate.sim_data.PLAN, "runs": runs}, ensure_ascii=False), encoding="utf-8")
    assert "에이전트가 조사한 송장" in app.page_simulation(0, "exception_invoices") and "발주 한 건씩" in app.page_simulation(0, "purchase_cost")
    for key in ("wrong_decisions", "avg_days_to_approve", "stockout_days"):
        assert 'id="detail"' in app.page_simulation(0, key)
app.SIM_DIR = results
print("ok")
