"""시뮬레이터 점검(모델 없음). 실행: .venv/bin/python test_simulate.py"""
import simulate

a = simulate.play("공급사 오류 증가", "에이전트", 1, True, days=20)
b = simulate.play("공급사 오류 증가", "가장 싼 곳", 1, True, days=20)
assert a == simulate.play("공급사 오류 증가", "에이전트", 1, True, days=20)             # 같은 조건이면 같은 결과
assert a != simulate.play("공급사 오류 증가", "에이전트", 2, True, days=20)             # 반복 번호가 다르면 사용량이 다르다
assert set(a["picked"]) != set(b["picked"]) and a["metrics"]["orders"] == b["metrics"]["orders"] > 0   # 발주처만 갈린다
assert a["metrics"]["purchase_cost"] > b["metrics"]["purchase_cost"]                    # 이력 좋은 곳이 조금 비싸다
assert a["metrics"]["exception_invoices"] < b["metrics"]["exception_invoices"]          # 그 대신 예외 송장이 적다
for result in (a, b):
    m = result["metrics"]
    assert m["wrong_decisions"] == m["overpaid"] == 0 and m["invoice_calls"] == m["exception_invoices"]   # 모델 없는 실행은 맞는 결정만 넣는다
    assert all(len(days) == 20 and min(days) >= 0 for days in result["stock"].values())
assert b["metrics"]["sourcing_calls"] == 0 and a["metrics"]["sourcing_calls"] == a["metrics"]["orders"]
print("ok")
