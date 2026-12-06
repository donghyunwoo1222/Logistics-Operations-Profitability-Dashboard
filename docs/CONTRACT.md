# 화면 ↔ 계산 계층 계약 (CONTRACT)

**상태:** Draft · **개정:** 1 · 구현 스텁: `app/calc.py` · 합격 조건: `docs/AC.md`
이 문서만 보고 화면 담당과 계산 담당이 따로 작업할 수 있어야 한다. PLAN.md 7절의 "계약 함수(제안)"를 확정한 것이다.

## 1. 규칙

1. **계산식 복제 금지.** 화면·리포트는 `app.calc` 함수의 반환값만 렌더한다. 이익, 이익률, 정시율, 증감률, 절감액, 견적, 환율 효과를 화면 코드에서 다시 계산하지 않는다. 필요한 값이 없으면 화면에서 만들지 말고 calc 에 추가를 요청한다.
2. **스키마 비의존.** 함수는 `conn`(`sqlite3.Connection`)과 필터 값만 받는다. 테이블·컬럼명은 calc 내부에서만 쓰며 화면은 알지 못한다. 스키마가 바뀌어도 이 문서의 시그니처는 바뀌지 않는다.
3. **'자료 없음'은 명시 상태로 반환한다.** 필터 범위에 자료가 없으면 `None`, 0, 빈 dict 가 아니라 `status = "no_data"`와 `reason` 을 반환하고, 화면은 `reason` 을 근거로 '자료 없음' 문구를 보여준다. 0은 "자료가 있고 값이 0"이라는 뜻이다.
4. **입력 위반은 예외가 아니라 `status = "invalid"`.** 화면은 `reason` 을 사용자 문구로 보여주고 기존 표시를 유지한다. 예외는 프로그래밍 오류(타입 오류 등)에만 쓴다.
5. **읽기 전용.** 함수는 DB 와 입력 dict 를 변경하지 않는다. 시나리오(개선안, 환율, 절감률)는 조회 결과일 뿐 확정 실적·정산을 바꾸지 않는다.

## 2. 공통 반환 형식 (envelope)

```python
{"status": "ok" | "no_data" | "invalid", "data": dict | None, "reason": str | None}
```

| status | data | reason | 화면 동작 |
|---|---|---|---|
| ok | 결과 dict | None | 값 렌더 |
| no_data | None | 사유(예: "2026-10 센터 C 세부 자료 없음") | '자료 없음' 표시 |
| invalid | None | 위반 사유 | 오류 안내, 계산 중단 |

헬퍼: `calc.ok(data)`, `calc.no_data(reason)`, `calc.invalid(reason)`. 화면은 `result["status"] == "ok"` 인지 먼저 확인한다.

## 3. 단위와 표기

| 항목 | 형식 |
|---|---|
| 금액 | 정수 KRW. 백만원·만원 환산은 화면 표시 전용(환산 함수는 화면 쪽 formatter, 계산 아님) |
| 건수 | 정수 |
| 비율 | 0~1 float (0.963 = 96.3%). `%` 변환·반올림은 표시 단계에서 소수 1자리 |
| 증감 | (이번 − 이전) ÷ 이전. 음수 가능. 이전 달 자료가 없으면 `mom` 은 `{"available": false}` 만 담는다(`None`·0 아님) |
| 월 | `"YYYY-MM"` 문자열 (가정: 2026-11 = 11월) |
| 센터·고객 | `"A"`~`"D"` 문자열 코드. 필터 없음은 `None` |
| 환율 | 원/EUR 정수 |
| 절감률 | 정수 % (0~20 허용) |

## 4. 함수

### 4.1 `get_month_summary(conn, month, center=None, customer=None) -> envelope`

카드·표·차트·리포트가 공유하는 월 요약.

```python
data = {
  "revenue": int, "opex": int, "operating_profit": int, "margin": float,
  "cost": {"labor": int, "transport": int, "other": int},
  "mom": {"available": bool, "prev_profit": int, "profit_change": float, "revenue_change": float},
  "on_time": {"on_time": int, "total": int, "rate": float},
  "customers": [{"customer": "C", "revenue": int, "opex": int, "profit": int}],
}
```

- 2026-11 전체 기대값(AC-001/002): revenue 482,000,000 · opex 428,000,000 · profit 54,000,000 · margin 0.112 · profit_change −0.10 · on_time 26,009/27,000.
- 센터 C 필터: `customers` 는 C·D만, on_time 5,885/6,500.
- 6~10월은 회사 전체 원장만 있으므로 `center`/`customer` 를 주면 `no_data`.

### 4.2 `get_center_delay(conn, month, center) -> envelope`

```python
data = {
  "total": int, "on_time": int, "delay_count": int, "on_time_rate": float,
  "target_rate": 0.97, "target_on_time": int, "gap_to_target": int,   # 목표 달성에 더 필요한 정시 건수
  "causes": [{"cause": "picking_wait", "count": int}, ...],            # 합계 == delay_count
}
```

센터 C 2026-11: total 6,500 · on_time 5,885 · delay_count 615 · target_on_time 6,305 · gap_to_target 420 · causes 피킹 대기 240(`picking_wait`), 포장 대기 165(`packing_wait`), 배차 지연 130(`dispatch_delay`), 원인 미확인 80(`unknown`).

### 4.3 `compare_scenarios(conn, month, center, scenarios) -> envelope`

입력 `scenarios = [{"name": "A", "extra_on_time": 450, "monthly_cost_krw": 3_600_000}, ...]`.

```python
data = {"target_rate": 0.97, "results": [
  {"name": "A", "projected_on_time": 6335, "projected_rate": 0.975, "meets_target": True,
   "shortfall": 0, "monthly_cost_krw": 3600000, "cost_per_order_krw": 8000},
]}
```

B: projected_on_time 6,235 · projected_rate 0.959 · meets_target False · shortfall 70 · monthly_cost 1,500,000 · cost_per_order 약 4,286(`round`). `extra_on_time <= 0` 이거나 지연 건수 초과면 `invalid`. 안끼리 지연 건을 공유하지 않는다(각각 독립 계산).

### 4.4 `simulate_savings(rates, base) -> envelope`

`rates = {"labor": 10, "transport": 5, "other": 0}`, `base = {"revenue", "labor", "transport", "other", "operating_profit"}`(정수 KRW, `get_month_summary` 결과에서 구성).

```python
data = {"monthly_saving": 24_000_000, "annual_saving": 288_000_000,
        "profit_after": 78_000_000, "margin_after": 0.1618}
```

절감률이 0~20 밖이거나 숫자가 아니면 `invalid`(자르지 않음). 모두 0이면 saving 0, profit_after = 원래 이익. base 는 변경하지 않는다. **`base` 인자는 이슈 #9 원문의 `simulate_savings(rates)` 에서 추가한 것이다**(DB 비의존 유지, 열린 질문 참조).

### 4.5 `reconcile_settlement(conn, month) -> envelope`

```python
data = {"matched": int,
        "mismatches": [{"line_id": str, "diff_krw": int, "kind": "under_billed" | "over_billed"}],
        "held": [{"line_id": str, "reason": "no_contract_price"}]}
```

차액 부호는 청구액 − 계약 기준액. 매출 −100,000(과소 청구, `under_billed`), 매입 +100,000(초과 청구, `over_billed`). 단가 없는 행은 `held`. 같은 입력을 다시 대조해도 결과가 같다(멱등).

### 4.6 `fx_effect(eur, base, scenario) -> envelope`

```python
data = {"base_krw": 3_000_000, "scenario_krw": 3_150_000, "effect_krw": 150_000}  # eur=2000, 1500 → 1575
```

환율이 `None` 이거나 0 이하이면 `invalid`.

### 4.7 `quote_price(cost_krw, margin_pct) -> envelope`

`data = {"price_krw": 15_625_000}` (원가 12,500,000, 마진 20%). 마진 100% 이상·음수, 원가 0 이하는 `invalid`. 이슈 원문에 없지만 AC-006 견적을 위해 추가했다.

### 4.8 `classify_delay(order) -> envelope`, `severity(delay) -> envelope`

```python
classify_delay({"order_id": str, "process": str, "shift": str, "cause_status": str}) -> {"cause": "picking_wait"|"packing_wait"|"dispatch_delay"|"unknown"}
severity({"cause": str, "delay_minutes": int, "customer_sla": str, "financial_krw": int})
      -> {"axes": {"financial": level, "customer": level, "time": level}, "level": max(axes)}
```

`level` 은 `"low" < "medium" < "high" < "critical"`. 축별 구간 기준은 AX-3 이슈에서 정한다(AC.md 가정 A4). 원인을 알 수 없으면 `unknown` 을 반환하며 임의 원인을 붙이지 않는다.

## 5. 변경 규칙

시그니처나 data 필드를 바꿀 때는 이 문서와 `app/calc.py` docstring, 영향받는 `tests/test_ac_*.py` 를 같은 변경에서 고치고 개정 번호를 올린다.
