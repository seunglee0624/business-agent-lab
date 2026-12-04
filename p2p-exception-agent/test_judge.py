"""judge.py 점검. 모델을 부르지 않는다. 실행: .venv/bin/python test_judge.py"""
import judge

text = "PO-2027 발주 70EA @9,500원, 2026-11-17 입고 합계 1250개. 9,500원과 일치."
changed = judge.corrupt_number(text)
assert "12,350원" in changed and changed.count("12,350") == 2, changed   # 같은 숫자는 모두 바뀐다
assert "PO-2027" in changed and "2026-11-17" in changed and "1250개" in changed  # 번호·날짜·다른 숫자는 그대로
assert judge.corrupt_number("숫자 없음 70개") is None

items = [{"id": "a", "variant": "real"}, {"id": "b", "variant": "number"}, {"id": "c", "variant": "decision"}]
yes = dict.fromkeys(judge.QUESTIONS, True)
grades = judge.judge(items, ask=lambda item: {**yes, "numbers_match": item["variant"] != "number"})
summary = "\n".join(judge.summarize(items, grades))
assert "숫자를 바꾼 근거) 1건 중 잡아낸 것: 1건" in summary and "결정을 바꾼 근거) 1건 중 잡아낸 것: 0건" in summary, summary
print("ok")
