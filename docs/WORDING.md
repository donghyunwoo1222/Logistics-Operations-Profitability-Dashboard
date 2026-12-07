# AI 문장 다듬기 (WORDING)

지연 안내문 초안(`app/severity.py`)과 월간 보고서(`app/monthly_report.py`)의 **말투만** LLM 으로 다듬는 선택 기능이다. 모든 데이터는 가상이다. 코드는 `app/wording.py`, 테스트는 `tests/test_wording.py`.

## AI 가 바꿔도 되는 것
- 문장의 말투와 표현(더 명확하고 공손하게).

## AI 가 바꾸면 안 되는 것
- 숫자·단위·날짜·ID·고유명사, 새 사실·원인·약속·보상·추가 사과, 손익 언급.
- 원인 미확인 표시('확인 중').

## 다듬은 뒤 확인하는 것 (모두 규칙, AI 판단 아님)
| 검사 | 걸리면 |
|---|---|
| 숫자·날짜가 원문의 근거 수치와 다름(보고서는 매출·운영비 등 항목·단위까지) | 원문 사용, 사유 '숫자 변경' |
| 통지문에 보상·환불·배상·재발 방지·책임·약속·영업이익·손익·원가 등이 새로 생김, '확인 중' 삭제, 원문에 없던 공정(피킹·포장·배차) 언급 | 원문 사용, '금지 표현' |
| 결과가 비었거나 원문의 1.5배 초과 | 원문 사용, '길이' |
| LLM 호출 중 오류 | 원문 사용, '오류' |

금지어 목록은 `wording.FORBIDDEN_NOTICE` 한 곳에 있다. 거절된 AI 문장은 화면·결과에 돌려주지 않는다.

## 근거 수치의 출처
숫자는 언제나 calc 계산 결과(보고서) 또는 calc 로 만든 원문(통지문)에서 온다. LLM 이 낸 숫자는 근거가 아니며, 원문과 다르면 버린다.

## 쓰는 법
```python
polisher = wording.make_polisher(llm_complete, kind="notice")   # 또는 "report"
text = severity.notice_draft(delay, sev, polisher)
rep = monthly_report.build(conn, month, polisher)               # rep["wording"] = {used_ai, blocked, reason}
```
`llm_complete(system, user, max_tokens=...)` 는 주입한다(이 모듈은 LLM 을 import 하지 않는다). polisher 를 안 주면 출력은 기존과 한 글자도 다르지 않다.

## 솔직한 한계
- 검사는 글자·숫자 수준이다. 어조나 뜻이 바뀌어도 알지 못한다. 정중한 문장이 독자를 오해하게 만들 수 있다.
- 금지어 목록 밖의 표현(예: 돌려 말한 보상 암시)은 못 막는다. 통지문의 숫자 대조는 원문에 이미 있는 숫자만 허용하는 값 대조다.
- 그래서 사람이 읽고 보낸다. 자동 발송은 없다.
- 실제 API 호출은 이 변경에서 검증하지 않았다(가짜 함수로만 시험).

관련: `docs/TIL/28-ai-wording-2026-12-07.md`, `docs/CONTRACT.md`, `app/number_guard.py`.
