# Logistics Operations & Profitability Dashboard

가상 3PL(물류 위탁) 회사의 **월별 손익 이상 발견, 정산 대조, 지연 예외 처리**를 자동화해 보는 포트폴리오 프로젝트입니다(Python + SQLite + pytest + Streamlit).

> **가상 데이터 고지.** 모든 거래·고객·센터·비용·실적·환율은 가상이며 실제 회사 데이터와 무관합니다. 효과 수치는 명시한 가정에 기반한 시뮬레이션이고 실제 절감 실적이 아닙니다.

문서: 계획 `docs/PLAN.md` · 인수 기준 `docs/AC.md` · 한 장 요약 `docs/SUMMARY_A4.md` · 시연 대본 `docs/DEMO_SCRIPT_A.md`, `docs/DEMO_SCRIPT_B.md` · 배포 안내(초안) `docs/DEPLOY.md` · 작업 기록 `docs/TIL/`

배포 링크와 시연 영상: 아직 없음(공개 전 사용자 확인 필요, `docs/DEPLOY.md` 참고).

## 해결하려는 업무 문제

- 월말마다 손익이 왜 나빠졌는지(매출보다 비용이 더 늘었는지) 엑셀로 합쳐서 찾는다.
- 청구서를 계약 단가와 한 행씩 대조하고, 지연 주문의 원인을 눈으로 분류해 통지 메일을 쓴다.
- 이 프로젝트는 그 일을 계산 함수와 규칙으로 옮기고, 사람이 판단해야 할 부분(가설 확인, 조치 결정)만 남깁니다.

## 구현된 기능 (화면에서 보이는 것)

화면은 `streamlit_app.py` 한 페이지입니다. 위에서 아래 순서입니다.

- 월·센터·고객 필터, 필터 초기화, 데이터 없는 범위는 '자료 없음'
- KPI 카드(매출·운영비·영업이익·이익률·정시 출고율), 월별 매출·운영비 차트
- 센터별 정시 출고율 표와 상세 보기, 고객 수익성 표
- 월간 리포트(관측·가설·확인할 자료, 규칙 기반 문장)
- 비용 절감 시뮬레이터(절감률 입력 → 월·연 절감액, 개선 후 이익·이익률)
- 센터 지연 상세: 지연 원인 4분류 대사, 심각도(재무·고객·시간 3축), 지연 주문 목록, 통지문 초안(자동 발송 없음)
- 개선안 A/B 비교(가상 시나리오, 입력 변경 가능)
- 확장 화면 탭 3개
  - 글로벌 운송: 한국–독일 가상 운송 1건(일정·지연·대체편·통지 이력·환율 효과와 추가 운임 분리), 신규 고객 견적, 서류 점검(가상 샘플)
  - 자동화 효과: 수작업 가정 입력과 자동 처리 시간 실측을 구분해 표시
  - 월간 보고서: 월 선택 → 보고서 미리보기, 숫자 가드(문장 속 숫자가 계산 결과에 없으면 차단. 매출·운영비·영업이익·이익률은 항목명 뒤 첫 숫자의 값·단위까지 대조. 그 밖의 숫자는 값만 대조하므로 문장의 의미까지 검증하지는 않음), Markdown 내려받기

## 구현됐지만 화면에는 없는 것 (CLI·테스트로 확인)

- **월마감 배치** `python -m app.close`: CSV 인입, 품질 검증, 집계, 정산 대조 요약을 한 번에 출력.
- **정산 대조**(`calc.reconcile_settlement`, 차액 ±100,000원 검출)와 **검토 큐**(`app/review_queue.py`, 승인·보류·감사 로그): `확장 화면 > 정산 대조` 탭(`app/ui_settlement.py`)에서 행별 차액(−100,000원/+100,000원), 검토 큐(탐지 7/7), 승인·보류·반려 처리와 처리 이력을 볼 수 있습니다. 처리는 데모용 로컬 메모리 DB에만 반영됩니다.

## 실행 방법 (Windows PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run streamlit_app.py
```

브라우저에서 `http://localhost:8501`이 열립니다. 포트를 바꾸려면 `--server.port 8781`을 붙입니다. 화면 데이터는 실행할 때 메모리에서 가상 데이터로 만들어지므로 별도 DB 준비가 필요 없습니다.

선택 명령:

```powershell
# 가상 데이터 DB 파일과 샘플 CSV 생성(data/ 아래, 저장소에는 올라가지 않음)
.\.venv\Scripts\python.exe -m app.seed
# 월마감 배치(위 seed 실행 후)
.\.venv\Scripts\python.exe -m app.close --month 2026-11
```

## 테스트

```powershell
.\.venv\Scripts\python.exe -m pytest
```

작성 시점 기준 259개 통과(실행 환경 Python 3.14, streamlit 1.68, pytest 9.2). 계산(`calc`)·정산·지연·시나리오·월간 보고서·숫자 가드와 화면 렌더(Streamlit 테스트 도구)를 다룹니다.

## 폴더 구조

```text
streamlit_app.py     화면 진입점 (계산은 app/ 함수 결과만 표시)
app/
  calc.py            계산 창구(요약·시뮬레이터·정산·시나리오·환율)
  schema.sql, db.py, seed.py   SQLite 스키마, 연결, 가상 데이터 생성
  alloc.py, settlement.py, review_queue.py   공통비 배부, 정산 대조, 검토 큐
  batch.py, close.py            CSV 인입·검증, 월마감 CLI
  delay.py, severity.py, scenarios.py   지연 분류, 심각도·통지문, 개선안 비교
  global_ship.py, doccheck.py   국제운송 1건, 서류 점검
  report.py, monthly_report.py, number_guard.py   리포트, 월간 보고서, 숫자 가드
  effect.py                     효과 계산과 자동 처리 시간 실측
  ui_*.py                       화면 조각
tests/               pytest (인수 기준 AC별 테스트 포함)
docs/                계획, 인수 기준, 규칙, 가정, 대본, 요약, 배포 안내, TIL
```

## 가정과 한계

- 모든 데이터는 가상입니다. 화면의 효과 수치(절감 시간·비용)는 수작업 소요 시간을 가정으로 넣은 시뮬레이션입니다. 실측은 자동 처리 시간뿐이고 실행·기계마다 달라집니다(`docs/EFFECT_ASSUMPTIONS.md`).
- 고객 D 적자와 C센터 지연의 인과관계는 단정하지 않습니다(리포트는 가설과 확인할 자료로만 표현).
- 개선안 A/B와 한국–독일 운송의 값은 예시 입력·가정값입니다(`docs/GLOBAL_CASE.md`).
- CSV 인입 형식은 실제 시스템 출력을 가정한 것입니다(`docs/IMPORT_FORMAT.md`).
- 통지문은 초안만 만들고 발송하지 않습니다.

## 범위 밖 (구현하지 않음)

- 로그인·권한
- WMS·ERP 등 실시스템 연동
- 실제 승인 워크플로(검토 큐 승인·보류는 함수·테스트까지만)
- LLM 문장화(리포트는 규칙 기반이며 문장 다듬기 훅 자리만 있고 외부 호출 없음)
- 실시간 환율, 통관(HS 코드) 판단
