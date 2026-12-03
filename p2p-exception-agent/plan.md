# 계획: 구매–지급 예외 조사 에이전트

작업 순서와 진행 상태를 적는다. 무엇을 만드는지와 규칙은 [requirements.md](requirements.md)에 있다.
최종 제출 2026-12-20. 단계별 날짜는 아직 정하지 않았다.

담당 표시: **나** = 사용자가 직접, **CC** = Claude Code.

## 단계

### 1. 스키마와 조회 도구 (CC)
- [x] `schema.sql`: 8개 테이블과 `decisions`
- [x] `tools.py`: 조회 도구 4개(`get_purchase_order`, `get_receipts`, `get_contract_price`, `get_past_invoices`)
- [x] `test_tools.py`: 이 폴더에서 `.venv/bin/python test_tools.py`를 실행하면 `ok`

### 2. 설계와 준비 (나)
설계는 [design-form.md](design-form.md)에 채운다. 평가용 시나리오는 거기에 적지 않는다.
- [x] 설정값, 결정 기준, 기본 데이터, 개발용 사례 10건의 초안 작성 (CC)
- [x] 초안 검토: 설정값과 결정 기준 (나, 2026-12-02 초안대로 확정)
- [x] 초안 검토: 개발용 사례 10건의 정답 (나, 2026-12-02 초안대로 확정)
- [ ] 발주서 없이 온 송장을 다룰지 결정
- [x] 이 폴더의 `.env`에 `ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY` 추가. 프로젝트는 이 폴더의 `.env`만 읽는다(양식은 `env.example`).
- [x] 제안서 마감일과 항목 확인

### 3. 규칙과 데이터 (CC, 2단계 뒤)
- [x] 설정 파일(`settings.toml`)
- [x] 수량·금액 차이 계산(`rules.py`의 `check`). 결과를 에이전트에 불일치 내역으로 넘긴다.
- [x] 정상 건 자동 승인 규칙(`rules.py`, 점검은 `test_rules.py`). 일치하지 않으면 에이전트로 넘긴다.
- [x] 개발용 데이터(`dev_cases.py`)와 DB 생성 스크립트(`seed.py`)

### 4. 조사 에이전트 (CC)
- [x] 이 폴더 전용 `.venv`에 `anthropic`, `python-dotenv` 설치(`requirements.txt`)
- [x] 도구 호출 루프와 지시문(`agent.py`). 지시문의 결정 기준은 설계가 나오면 다듬는다.
- [x] 최종 결정값 enum 제한(`submit_decision` 도구, strict)
- [x] 조회 기록과 판단 근거를 `decisions`에 저장
- [x] `test_agent.py`: 가짜 모델로 루프 점검. `--live`를 붙이면 실제 모델을 한 번 부른다(과금).
- [x] 개발용 사례로 동작 확인: `run.py --dev`. 2026-12-02 첫 실행 8/10, 두 가지를 고친 뒤 10/10 (각 1회 실행)
  - D08: 모델이 계약 단가 조회에 부품 번호를 넣었고 도구가 "계약 없음"으로 답했다. 도구가 부품 번호도 받고, 없는 품목은 오류로 알리게 고쳤다.
  - D10: 입고된 만큼만 청구한 건을 보류로 판단했다. 지시문의 보류 조건을 "청구 수량이 입고 합계보다 많을 때"로 분명히 했다.

### 5. 평가 준비
- [ ] 평가용 시나리오와 정답셋 설계, 몇 건은 실무자나 교수님께 확인 (나)
- [x] 단순 규칙 기준선 (CC): `evaluate.py`의 `baseline`. 모델 없이 불일치 종류만 보고 정한다.
- [x] 평가 실행기 (CC): `evaluate.py`. 3회 반복, 유형별 일치율, 평균과 표준편차, 넘긴 비율, 회차 간 불일치 건수. 사례별 결과는 `eval_results/`에 JSON으로 저장.
  - 개발용 사례로 확인(2026-12-02): 기준선 70%, 규칙+에이전트 100% ± 0, 3회 결과가 달랐던 사례 0건. 지시문을 이 사례에 맞춘 뒤의 수치라 성능 근거는 아니다.
- [x] 평가용 사례 `eval_cases.py` (CC, 2026-12-02): 사용자 요청으로 무작위 생성기로 바꿈. 28건(같은 유형 12, 경계선 10, 낯선 유형 6). 사용자가 직접 쓰던 파일은 `eval_cases.old-copy.py`로 보관.
- [ ] 생성된 정답 표본 확인 (나): `.venv/bin/python eval_cases.py`로 목록을 보고 5건 정도 확인. 특히 낯선 유형 3가지의 정답.
- [ ] 평가 실행: `.venv/bin/python evaluate.py eval_cases`. 지시문 지문 `d97713e7c896`으로 고정한 상태에서 실행한다. `dev_cases.py`와 같은 형식. Claude Code는 이 파일과 그 결과 JSON을 열지 않는다.
- [ ] LLM 채점자 모델 선택과 채점 지시문 (나 + CC)
- [ ] 판단 근거 일부를 직접 채점 (나)

### 6. 평가 실행
- [ ] 직접 채점한 결과와 LLM 채점자의 일치율 확인
- [ ] 단일 에이전트와 기준선 평가 수치
- [ ] 낯선 유형을 담당자에게 넘기는지 확인
- [ ] 틀린 건 분석

### 7. 선택 항목 (일정이 밀리면 이 순서대로 생략)
- [ ] 검토 에이전트 추가, 같은 시나리오로 단일 구조와 비교
- [ ] 메모리(공급사별 처리 이력)
- [ ] 화면 다듬기

### 8. 마무리
- [ ] 현황 화면 하나. 평가가 끝나기 전에는 손대지 않는다.
- [ ] README(Known limitations, "수업 내용 적용" 표)
- [ ] 시연 영상 (나)

## 제출 일정

- [x] 제안서 PDF 제출 (나): 2026-12-03 제출 완료. 초안 `proposal/proposal.pdf`, 원본 `proposal/proposal.html`. 이름·학번 칸을 채운다.
- [ ] 공개 GitHub 저장소와 커밋 이력. 이 폴더는 아직 커밋하지 않았다.
- [ ] README(1,500단어 이내)와 영상(10~20분): 12/20 23:59.

## 지금 상태 (2026-12-02)

1~4단계와 5단계의 기준선·평가 실행기가 끝났다. 개발용 사례 10건은 3회 모두 정답과 일치한다.
다음은 사용자가 평가용 사례(`eval_cases.py`)를 만드는 일이다. 그 뒤 채점자 모델과 채점 지시문을 정한다.

## 실행 방법 (이 폴더에서)

- `.venv/bin/python seed.py`: `p2p.db`를 개발용 데이터로 새로 만든다. 이전 결정 기록은 지워진다.
- `.venv/bin/python run.py 송장번호`: 송장 한 건 처리.
- `.venv/bin/python run.py --dev`: 개발용 사례 10건을 처리하고 정답과 비교한다. 모델을 부르므로 과금된다.
- `.venv/bin/python evaluate.py dev_cases`: 개발용 사례를 3회 돌려 기준선과 비교한다. 과금된다.
- `.venv/bin/python evaluate.py eval_cases --check`: 평가용 사례의 형식과 규칙 단계만 확인한다. 무료.
- `.venv/bin/python evaluate.py eval_cases`: 평가용 사례. 사용자가 직접 실행한다.
- `.venv/bin/python test_tools.py`, `test_agent.py`, `test_rules.py`: 모델을 부르지 않는 점검.
