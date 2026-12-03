"""송장을 처리한다: 규칙 검사 → (불일치면) 에이전트 조사 → 결정 기록.

실행(이 폴더에서):
  .venv/bin/python run.py 송장번호    송장 한 건 처리
  .venv/bin/python run.py --dev       개발용 사례를 모두 처리하고 정답과 비교 (모델 호출, 과금됨)
먼저 .venv/bin/python seed.py로 p2p.db를 만들어야 한다.
"""
import sys

import anthropic

import agent
import dev_cases
import rules
import tools


def process(invoice_id, settings, client=None):
    """송장 한 건을 처리해 (누가 결정했나, 결과)를 돌려준다."""
    verdict = rules.check(invoice_id, settings)
    if verdict["result"] != "agent":
        decided_by = "rule"
        result = {"decision": verdict["result"], "reason": verdict["reason"], "supplier_message": "", "tool_calls": []}
    else:
        decided_by = "agent"
        result = agent.investigate(invoice_id, settings, verdict["findings"], client)
        total = tools.get_invoice(invoice_id)["total_amount"]
        limit = settings["agent_approve_limit_won"]
        if result["decision"] == "approve" and total > limit:
            # 한도는 지시문에만 맡기지 않고 코드로도 막는다.
            result = {**result, "decision": "escalate",
                      "reason": f"[프로그램] 합계 {total}원이 에이전트 승인 한도 {limit}원을 넘어 담당자에게 넘김. "
                                f"에이전트의 원래 판단(승인): {result['reason']}"}
    agent.record(invoice_id, result, decided_by)
    return decided_by, result


def show(invoice_id, decided_by, result):
    print(f"[{invoice_id}] {decided_by}: {result['decision']}")
    print(f"  근거: {result['reason']}")
    if result["supplier_message"]:
        print(f"  공급사 문의 초안: {result['supplier_message']}")
    if result["tool_calls"]:
        print("  조회:", ", ".join(call["tool"] for call in result["tool_calls"]))


def run_dev(settings):
    correct = 0
    for case in dev_cases.CASES:
        invoice_id = case["invoices"][0][0]
        decided_by, result = process(invoice_id, settings)
        ok = (decided_by, result["decision"]) == case["expected"]
        correct += ok
        print(f"{'O' if ok else 'X'} {case['case']} {case['type']} | 정답 {'/'.join(case['expected'])}")
        show(invoice_id, decided_by, result)
    print(f"\n일치 {correct}/{len(dev_cases.CASES)}")


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    if not tools.DB_PATH.exists():
        sys.exit("p2p.db가 없습니다. 먼저 .venv/bin/python seed.py를 실행하세요.")
    settings = rules.load_settings()
    try:
        if sys.argv[1] == "--dev":
            run_dev(settings)
        else:
            show(sys.argv[1], *process(sys.argv[1], settings))
    except ValueError as error:
        sys.exit(str(error))
    except anthropic.AuthenticationError:
        sys.exit("API 키가 거부됐습니다. 이 폴더의 .env에 있는 ANTHROPIC_API_KEY를 확인하세요.")
    except anthropic.RateLimitError:
        sys.exit("호출 한도에 걸렸습니다. 잠시 뒤 다시 실행하세요.")
    except anthropic.APIStatusError as error:
        sys.exit(f"API 오류({error.status_code}): {error.message}")
    except anthropic.APIConnectionError:
        sys.exit("Anthropic 서버에 연결하지 못했습니다. 인터넷 연결을 확인하세요.")


if __name__ == "__main__":
    main()
