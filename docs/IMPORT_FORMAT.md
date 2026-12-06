# CSV 인입 형식 (월마감 배치, 이슈 #15)

> **가정입니다.** 아래 형식은 실제 WMS·ERP 출력을 *가정*해 이 프로젝트가 정한 것이다. 실제 시스템의 컬럼명·코드값과는 다를 수 있고, 모든 데이터는 가상이다.
> 샘플 파일은 `python -m app.seed` 가 `data/import/2026-11/` 에 만든다.

## 실행

```powershell
.\.venv\Scripts\python.exe -m app.seed
.\.venv\Scripts\python.exe -m app.close --month 2026-11
```

| 옵션 | 기본값 | 의미 |
|---|---|---|
| `--month` | (필수) | 마감 월 `YYYY-MM` |
| `--db` | `data/logistics.db` | SQLite 파일 |
| `--in-dir` | `data/import/<month>` | `orders.csv`·`ops.csv`·`billing.csv` 위치 |
| `--out-dir` | `data/close` | `quality_<month>.md`, `quarantine_<month>.csv`, `close_log.csv`(실행마다 1행: 시각·건수·총 ms) |

종료 코드: `0` 완료(격리 행이 있어도), `2` 치명 오류(월 형식, 파일 없음, 헤더에 필요한 열 없음).
전제: 센터·고객·계약 단가·서비스 실적(`service_actual`)은 마스터로 DB 에 이미 있다. 배치는 거래 행(주문·월 실적·청구행)을 인입한다.

## 파일 공통

UTF-8(BOM 허용), 쉼표 구분, 첫 줄 헤더. 값 앞뒤 공백은 제거. 빈 값은 NULL. 리포트의 **행 번호는 파일 줄 번호**(헤더 = 1행, 첫 데이터 = 2행). 열 순서는 자유, 열 이름은 정확히 일치해야 한다.

## orders.csv — WMS 주문 출력

| 열 | 필수 | 형식·값 |
|---|---|---|
| order_id | ○ | 문자열, 파일·DB 안에서 유일 |
| center_id, customer_id | ○ | DB 의 센터·고객 코드. 고객의 소속 센터와 일치해야 함 |
| planned_ship_date | ○ | `YYYY-MM-DD`, 마감 월 안 |
| cutoff_ts | ○ | `YYYY-MM-DDTHH:MM:SS` 출고 마감 시각 |
| actual_ship_ts | 취소가 아니면 ○ | `YYYY-MM-DDTHH:MM:SS` |
| cancelled | ○ | `0` / `1` |
| delay_cause | 지연일 때 | `picking` `packing` `dispatch` `unknown` 또는 빈 값 |
| process | ○ | `picking` `packing` `dispatch` |
| shift | ○ | `day` `evening` `night` |
| cause_status | ○ | `not_delayed` `confirmed` `unconfirmed` |

일관성: 취소가 아닌 주문은 `actual_ship_ts > cutoff_ts` ⇔ `delay_cause` 있음 ⇔ `cause_status != not_delayed`.

## ops.csv — WMS 월 실적 집계

| 열 | 필수 | 형식·값 |
|---|---|---|
| service_month | ○ | `YYYY-MM` = 마감 월 |
| center_id, customer_id | ○ | 위와 같음 |
| target_cnt | ○ | 정수 ≥ 0 (대상 출고) |
| ontime_cnt | ○ | 정수, **0 ≤ 정시 ≤ 대상** |

이 행은 주문(DB + 이번 `orders.csv`)에서 다시 센 대상·정시 건수와 같을 때만 반영한다. 다르면 `orders_mismatch` 로 격리(집계가 주문과 어긋난 채 화면에 올라가지 않게).

## billing.csv — ERP 청구행

| 열 | 필수 | 형식·값 |
|---|---|---|
| invoice_id, line_no | ○ | 키. line_no 정수 > 0 |
| actual_id | ○ | DB 의 서비스 실적 ID(증빙). 실적 제공일이 마감 월 안 |
| direction | ○ | `sales`(매출) / `purchase`(매입) |
| service | ○ | 서비스 코드(예: outbound) |
| unit | ○ | `EA` `BOX` `PLT` `TRIP` |
| billed_qty | ○ | 정수 ≥ 0 |
| billed_unit_price | 아니오 | 정수 ≥ 0. **비어 있어도 통과**(단가 없는 청구는 정산 대조가 다룬다) |
| billed_amount_krw | ○ | 정수(음수 = 크레딧 노트 허용) |
| currency | ○ | `KRW` 만 인입 |

## 품질 규칙과 격리 (한 행은 처음 걸린 규칙 하나로 격리)

| 규칙 | 뜻 |
|---|---|
| missing_required | 필수값 누락 |
| invalid_format | 정수·날짜·시각 형식 오류(2026-11-31 같은 없는 날짜 포함) |
| invalid_code | 허용 코드 밖(shift=`mid` 등) |
| unknown_ref | 없는 센터·고객 조합, 없는 실적 ID |
| out_of_month | 마감 월 밖의 행 |
| range_violation | 정시 > 대상, 음수 수량 등 |
| flag_inconsistent | 지연 표시와 시각이 모순 |
| unit_invalid / currency_mismatch | 단위 코드 오류 / 통화가 KRW 아님 |
| duplicate_in_file | 파일 안 키 중복(먼저 나온 행이 원본, 뒤 행 격리) |
| conflict_existing | DB 에 같은 키가 있고 값이 다름 → **덮어쓰지 않고** 격리 |
| orders_mismatch | ops 행이 주문 집계와 다름 |

## 배치가 *하지 않는* 것 — 품질 검증 vs 정산 대조

- 품질 검증은 "파일이 깨졌는가"(형식·필수·범위·중복 키)를 본다.
- "청구서가 계약과 다른가"(단가 누락, 계약 단위와 다른 단위(예: 계약 EA·청구 BOX), 같은 실적의 중복 청구, 차액)는 형식이 맞는 행이므로 **격리하지 않고 DB 에 넣어** 정산 대조(`app/settlement.py`)가 보류·불일치로 판정하고 검토 큐(`app/review_queue.py`)에 올린다. 격리하면 사람이 볼 큐에 못 올라가기 때문이다.
- `unit_invalid` 는 허용 코드 밖의 값(`개`, `ea `)만 잡는다. `BOX` 처럼 유효한 코드가 계약 단위와 다른 경우는 정산 대조의 몫이다.

## 멱등과 트랜잭션

- 검증은 쓰기 전에 모두 끝낸다. 통과한 행만 **한 트랜잭션**으로 INSERT 하며, 중간에 예외가 나면 전부 되돌린다.
- 같은 파일을 다시 실행하면 모든 행이 `변화없음`이고 DB 값·건수가 같다(테스트: `tests/test_batch.py::test_rerun_is_idempotent`).
- 실행 기록은 `audit_log` 에 `close.run` 으로 한 줄 추가된다(감사 로그는 추가 전용).
- shortcut: 파일 전체를 메모리에 올려 검증한다(월 약 3만 행 기준 0.5초 안팎). 수백만 행이면 청크 처리로 바꾼다.
