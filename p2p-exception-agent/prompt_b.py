"""실험: 조사 에이전트 지시문에 ADDED를 덧붙인 것(B)으로 평가를 돌린다. agent.py는 고치지 않는다.

실행(이 폴더에서): .venv/bin/python prompt_b.py eval_cases_fix     (evaluate.py와 같은 인자, 과금됨)
결과 파일의 지시문 지문이 agent.py 그대로일 때(d97713e7c896)와 다르게 남는다.
"""
import agent
import evaluate

ANCHOR = "억지로 판단하지 마세요."
ADDED = ("\n- ask_supplier와 escalate가 겹칠 때: ask_supplier는 원인이 위에 적은 세 가지(단가가 높게 청구됨, 마감된 발주서의 초과 청구, 중복 청구) "
         "그대로일 때만 고릅니다. 숫자가 그 조건에 걸리더라도 조회한 자료를 보면 원인이 그 세 가지가 아닌 다른 종류로 보이는 경우에는 공급사에 묻지 말고 escalate합니다.")

assert agent.SYSTEM_PROMPT.count(ANCHOR) == 1
agent.SYSTEM_PROMPT = agent.SYSTEM_PROMPT.replace(ANCHOR, ANCHOR + ADDED)

if __name__ == "__main__":
    evaluate.main()
