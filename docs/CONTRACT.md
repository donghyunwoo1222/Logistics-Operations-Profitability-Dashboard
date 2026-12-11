# 화면 ↔ 계산 계층 계약 (CONTRACT)

**상태:** Draft · **개정:** 3 · 구현 스텁: `app/calc.py` · 합격 조건: `docs/AC.md`
이 문서만 보고 화면 담당과 계산 담당이 따로 작업할 수 있어야 한다. PLAN.md 7절의 "계약 함수(제안)"를 확정한 것이다.

## 1. 규칙

1. **계산식 복제 금지.** 화면·리포트는 `app.calc` 함수의 반환값만 렌더한다. 이익, 이익률, 정시율, 증감률, 절감액, 견적, 환율 효과를 화면 코드에서 다시 계산하지 않는다. 필요한 값이 없으면 화면에서 만들지 말고 calc 에 추가를 요청한다. 목표 정시율(97%)·충족 여부·운영비 증감·개선 건수·확정 환율·선택한 대체편 운임·견적 원가/이익 같은 **업무 판단 값도 calc 가 필드로 준다**(목표는 `app/delay.py` 의 `TARGET_RATE_PCT` 한 곳). 화면·리포트는 상수나 비교식을 따로 두지 않는다.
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
| 월 | `"YYYY-MM"` 문자열, 월 01~12 (가정: 2026-11 = 11월). 검증은 `calc.month_error` 하나이며 `2026-13` 은 모든 함수에서 `invalid` |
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
  "mom": {"available": bool, "prev_profit": int, "profit_change": float, "revenue_change": float, "opex_change": float},
  "on_time": {"on_time": int, "total": int, "rate": float, "target_rate": 0.97, "meets_target": bool},  # 합계 0 이면 rate·meets_target 은 None
  "customers": [{"customer": "C", "revenue": int, "opex": int, "profit": int}],
  "loss_customers": ["D"],  # customers 중 profit<0 인 고객ID. 센터·고객 필터를 따르고, 고객 자료가 없는 달(6~10월)은 []. UI 는 이 필드만 읽는다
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
  "meets_target": bool,                                                # 정시 건수 ≥ 목표 정시 건수(반올림 전 정수 비교)
  "causes": [{"cause": "picking_wait", "count": int}, ...],            # 합계 == delay_count
  "top_cause": {"cause": str, "count": int} | None,   # 확인된 원인(unknown·0건 제외) 중 최다. 없으면 None. 동률이면 CAUSES 순서 첫 번째
  "tied": [str, ...],                                  # 최다가 동률일 때만 그 원인 목록(2개 이상), 아니면 []
  "unknown_count": int,                                # 원인 미확인('unknown') 건수. UI 는 순위·합산을 하지 않고 이 값만 읽는다
}
```

센터 C 2026-11: total 6,500 · on_time 5,885 · delay_count 615 · target_on_time 6,305 · gap_to_target 420 · causes 피킹 대기 240(`picking_wait`), 포장 대기 165(`packing_wait`), 배차 지연 130(`dispatch_delay`), 원인 미확인 80(`unknown`).

### 4.3 `compare_scenarios(conn, month, center, scenarios) -> envelope`

입력 `scenarios = [{"name": "A", "extra_on_time": 450, "monthly_cost_krw": 3_600_000}, ...]`.

```python
data = {"target_rate": 0.97,
  "baseline": {"on_time": int, "rate": float, "meets_target": bool, "shortfall": int},   # 기준 행. 이미 목표를 넘으면 meets_target=True
  "results": [
  {"name": "A", "extra_on_time": 450, "projected_on_time": 6335, "projected_rate": 0.975, "meets_target": True,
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

절감률이 0~20 밖이거나 숫자가 아니면 `invalid`(자르지 않음). 매출이 0 이하이면 절감액·이익은 계산하고 `margin_after` 는 `None`(`get_month_summary` 의 `margin` 과 같은 규칙). 모두 0이면 saving 0, profit_after = 원래 이익. base 는 변경하지 않는다. **`base` 인자는 이슈 #9 원문의 `simulate_savings(rates)` 에서 추가한 것이다**(DB 비의존 유지, 열린 질문 참조).

### 4.5 `reconcile_settlement(conn, month) -> envelope`

```python
data = {"matched": int,
        "mismatches": [{"line_id": str, "diff_krw": int, "kind": "under_billed" | "over_billed"}],
        "held": [{"line_id": str, "reason": "no_contract_price"}]}
```

차액 부호는 청구액 − 계약 기준액. 매출 −100,000(과소 청구, `under_billed`), 매입 +100,000(초과 청구, `over_billed`). 단가 없는 행은 `held`. 같은 입력을 다시 대조해도 결과가 같다(멱등).

보류 사유(`held.reason`)는 `no_contract_price` 외에 `unit_mismatch`, `duplicate_billing`, `no_billing`, `attribute_mismatch`(청구행의 방향·서비스가 연결된 서비스 실적과 다름)가 있다. 중복 청구의 '원본'은 **먼저 입력된(삽입 순서) 청구행**이고, 청구서 번호의 사전순은 쓰지 않는다. `data.detection` 은 `{answer_key_applies, planted, detected, rate, false_positives}` 이며, 심어둔 오류 정답표(seed 의 11월 가상 데이터)의 행이 모두 그 달 청구행에 있을 때만 `answer_key_applies=True` 이고 숫자가 채워진다. 아니면 `planted·detected·rate` 는 `None`, `false_positives` 는 `[]`(다른 달에 7/7 을 0/7 로 보이지 않게).

### 4.6 `fx_effect(eur, base, scenario) -> envelope`

```python
data = {"base_krw": 3_000_000, "scenario_krw": 3_150_000, "effect_krw": 150_000}  # eur=2000, 1500 → 1575
```

환율이 `None`·숫자가 아님(문자열·bool·NaN·무한대)·0 이하이거나 EUR 금액이 유한한 숫자가 아니면 `invalid`(예외를 던지지 않는다). 환율은 float 도 허용한다(`fx_snapshot.rate_krw` 가 REAL).

### 4.7 `quote_price(cost_krw, margin_pct) -> envelope`

`data = {"price_krw": 15_625_000}` (원가 12,500,000, 마진 20%). 원가·마진이 정수가 아니거나(float·bool·문자열: 원 단위 정수 계약), 마진 100% 이상·음수, 원가 0 이하는 `invalid`. 이슈 원문에 없지만 AC-006 견적을 위해 추가했다.

### 4.8 `classify_delay(order) -> envelope`, `severity(delay) -> envelope`

```python
classify_delay({"order_id": str, "process": str, "shift": str, "cause_status": str}) -> {"cause": "picking_wait"|"packing_wait"|"dispatch_delay"|"unknown"}
severity({"cause": str, "delay_minutes": int, "customer_sla": str, "financial_krw": int})
      -> {"axes": {"financial": level, "customer": level, "time": level}, "level": max(axes)}
```

실제 반환: `level`·`axes` 값은 **정수 1~5**(1 경미 · 2 보통 · 3 주의 · 4 중대 · 5 치명)이고 `level = max(axes)`. `data` 에는 `label`(`low`·`moderate`·`significant`·`major`·`critical`)과 `label_ko`, `drivers`(최고값 축), `escalation_to` 도 있다. 구간 기준은 `docs/DELAY_RULES.md` 3절(AC.md 가정 A4는 구조만 합의했고 값은 AX-3 구현에서 정함). 원인을 알 수 없으면 `unknown` 을 반환하며 임의 원인을 붙이지 않는다.

### 4.9 글로벌 운송·견적 창구

화면(`app/ui_global.py`)은 아래 반환값만 렌더한다. 구현은 `app/global_ship.py`, 창구는 `app/calc.py`.

- `shipment_fx(conn, shipment_id, scenario_rate, base_rate=None, amount_kind="revenue")` → `confirmed_rate`(fx_snapshot 그대로, 예 1500.4), `confirmed_krw`, `base_rate`, `base_is_assumption`(`base_rate` 를 직접 준 경우 True: 화면은 '가정'으로 따로 표시), `base_krw`, `scenario_krw`, `fx_effect_krw`, `freight_change_cost_krw`(선택한 대체편 추가 운임), `net_profit_impact_krw`. 환율 효과와 운임은 별도 항목이다.
- `shipment_alternatives(conn, shipment_id)` → 대체편 목록과 `chosen_extra_freight_krw`.
- `quote_estimate(ship_n, ship_price, store_n, store_price, fixed_krw, margin_pct)` → `cost_krw`, `price_krw`, `profit_krw`(제안가 − 원가). 입력이 음수·비정수이거나 마진 범위 밖이면 `invalid`.
- `on_time_target()` → `target_rate`(목표 정시율 단일 기준).

### 4.10 `get_trend(conn) -> envelope`
- data: `months`(월별 `{month, revenue, opex, profit, assumed, centers_assumed, customers_assumed, failed, centers|None, customers|None}`), `assumed_months`, `skipped`(`[{month, reason}]`).
- `centers_assumed`/`customers_assumed`는 분해별 출처(True=가정 표에서 채움)이고 `assumed`는 둘 중 하나라도 True일 때 True. 화면의 '(가정)' 라벨은 분해별 플래그를 따른다.
- 원장에 합계(ALL) 행이 있는 달은 월 요약이 고객 분해를 만들지 않는다(`customers=[]`). 그 달에 고객 원장 행이 따로 있고 매출·운영비가 합계와 원 단위로 맞으면 그 배부를 확정으로 쓰고, 안 맞으면 고객 이익은 가정 표에서 채운다(가정 행도 없으면 `customers`는 None, 화면은 '자료 없음'). 합계와 대조되지 않은 고객 배부 자료를 확정으로 표시하지 않기 위함이다.
- 가정 표에만 있고 월별 원장에 없는 달도 `failed=True`로 `months`에 남고 이유가 `skipped`에 적힌다.
- 회사 합계(매출·운영비·이익)는 항상 확정 원장 값이다. 센터 정시율(`centers`)과 고객 이익(`customers`)은 **각각** 확정 자료(`monthly_ops`, 원장 고객 배부)가 있으면 그것을 쓰고, 없는 쪽만 가정 표(`trend_assumption`)로 채운다. 가정으로 채운 달만 `assumed=True`이며 `assumed_months`에 든다.
- 월 요약이 실패한 달은 `failed=True`, 값은 모두 `None`(0이 아님)으로 `months`에 남고 이유는 `skipped`에 적힌다. 원장이 비어 있으면 `no_data`.

### 4.11 `get_cost_to_serve(conn, month, center=None, customer=None) -> envelope`
- 고객별 주문당 매출·비용·이익(cost-to-serve). 분자 = 공통비 배부 후 고객 손익(`alloc.allocate_month`), 분모 = 대상 출고 건수(`monthly_ops.target_cnt`, 취소 제외, 배부와 같게 고객 소속 센터 행만). 원 단위 반올림(0.5는 0에서 먼 쪽, 적자도 대칭).
- data: `customers`(`[{customer, center, orders, revenue_per_order, opex_per_order, profit_per_order, cost_per_order{labor,transport,other}, center_avg{revenue_per_order, opex_per_order}|None, gap_revenue, gap_opex}]`, 주문당 이익 낮은 순), `company`(표 안 고객 중 출고 건수 있는 고객 합계 `{orders, revenue_per_order, opex_per_order, profit_per_order}`, 미배부 공통비 제외).
- `customers[]`에는 `revenue`, `opex`(원 단위 총액)도 있다. `center_avg`는 필터와 무관하게 그 센터에서 출고 건수가 있는 고객 기준이고, `gap_*`는 고객 값 − 센터 평균이다. 차이가 매출 쪽인지 비용 쪽인지 나눠 보일 뿐 원인 판정이 아니다.
- 운영 실적 행이 없는 고객은 `orders`가 None(자료 없음)이고, 0건이면 0. 둘 다 주문당 값은 None. 회사 합계(ALL)만 있는 달은 `no_data`. 확정 표는 읽기만 한다.

### 4.12 `get_repricing(conn, month, customer, margin_pct) -> envelope`
- 한 고객이 목표 이익률(`margin_pct`, 0 이상 100 미만 정수 %)을 내려면 단가를 얼마로 하거나 비용을 얼마로 줄여야 하는지. 4.11 결과의 원 단위 총액에서 계산하고 반올림은 마지막에 한 번.
- data: `customer, orders, margin_pct, revenue_per_order, opex_per_order`, `breakeven_price`(⌈운영비 ÷ 건수⌉), `target_price`(⌈운영비 ÷ (1 − 이익률) ÷ 건수⌉), `price_gap`(max(목표 단가 − 현재 주문당 매출, 0)), `monthly_revenue_gap`(max(목표 단가 × 건수 − 매출, 0)), `max_cost_at_current_price`(⌊매출 × (1 − 이익률) ÷ 건수⌋), `cost_gap`, `monthly_cost_gap`(max(운영비 − 매출 × (1 − 이익률), 0)).
- 단가 길과 비용 길은 둘 중 하나를 고르는 기준이며 더하지 않는다. 건수는 이번 달 그대로라는 가정(가격 탄력성 미반영). 건수 자료가 없거나 운영비 ≤ 0이면 `no_data`.

### 4.13 `get_inventory_plan(conn, month, center=None, customer=None) -> envelope`
- 고객사 재고·수요 계획. `inventory_assumption`(전부 가정, 단위 박스)만 읽는다. 산식은 `app/inventory.py` 한 곳. 결과에 `assumed: True`와 가정값 `assumptions`가 붙는다.
- 선택 월에서 거꾸로 달이 빠짐없이 이어진 구간만 쓴다. 수불(기초 + 입고 − 출고 = 기말, 이번 달 기초 = 지난달 기말)이 어긋나면 `invalid`.
- data `customers[]`: `opening, inbound, outbound, ending, avg_inventory, turnover, days_of_supply`(평균재고 ÷ 이번 달 하루 출고, 실적), `forecast_next`(3개월 이동평균), `coverage_days`(기말 ÷ 예측 하루 출고), `mape, mape_months, forecast_rmse`(같은 방법으로 지난달을 예측한 오차, MAPE 는 실제 출고 0인 달 제외), `safety_stock`(⌈z × RMSE × √(리드타임 ÷ 30)⌉), `reorder_point`(⌈최근 3개월 출고 합 ÷ 3 × 리드타임 ÷ 30⌉ + 안전재고), `status`, `months_used`. 계산할 수 없는 값은 None.
- `status`(앞의 것 우선): '무출고 재고 검토'(출고 0, 기말 > 0) → '보충 검토'(기말 < 재주문점) → '과잉 재고 검토'(커버 일수 > 45일) → '정상', 지표가 없으면 None. 고객 단위 선별 지표이며 입고 예정은 반영하지 않는다.

### 4.14 `get_action_items(conn, month) -> envelope`
- 그 달 회사 전체에서 검토할 일. 판정은 4.1·4.2·4.5·4.11·4.13 결과를 그대로 쓰고 새로 판정하지 않는다. 필터와 무관.
- data: `items`(순서: `settlement_review{count(미결 행), queued(검토 대상 행), mismatch, held}` — 승인·보류·반려 기록이 있는 행은 count 에서 빠지고 미결이 0이면 항목 없음 → `loss_customer{customer, profit, profit_per_order}` → `ontime_miss{center, on_time, total, rate, target_rate, gap_to_target}` → `inventory{customer, status, ending, reorder_point, coverage_days, assumed}`), `sources{ledger: 'customer'|'total_only', ops, settlement, inventory_assumed}`, `unavailable`(자료가 없어 만들지 못한 판정과 사유. 0건으로 보이지 않게).

## 5. 변경 규칙

시그니처나 data 필드를 바꿀 때는 이 문서와 `app/calc.py` docstring, 영향받는 `tests/test_ac_*.py` 를 같은 변경에서 고치고 개정 번호를 올린다.
