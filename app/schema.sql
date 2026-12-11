-- 가상 3PL 데이터 모델. 모든 데이터는 가상이다. 금액은 정수 KRW(원), 화면에서만 백만원으로 환산한다.
-- 규칙을 DB에 둔 것: 유일성, 범위(0<=정시<=대상), 적용일 중첩, 환율>0, 코드값. (우회 입력이 불가능해야 하는 것)
-- 코드에 둔 것: 정시 판정(실제출고<=마감), 청구액 재계산·대사. (업무 해석이라 calc 계층이 맡는다)

CREATE TABLE IF NOT EXISTS center (
  center_id TEXT PRIMARY KEY,
  name      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS customer (
  customer_id TEXT PRIMARY KEY,
  name        TEXT NOT NULL,
  center_id   TEXT NOT NULL REFERENCES center(center_id)
);

CREATE TABLE IF NOT EXISTS partner (
  partner_id TEXT PRIMARY KEY,
  name       TEXT NOT NULL,
  kind       TEXT NOT NULL CHECK (kind IN ('transport','warehouse','other'))
);

-- 월별 운영 실적: 서비스월+센터+고객이 복합키
CREATE TABLE IF NOT EXISTS monthly_ops (
  service_month TEXT NOT NULL CHECK (service_month GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]'),
  center_id     TEXT NOT NULL REFERENCES center(center_id),
  customer_id   TEXT NOT NULL REFERENCES customer(customer_id),
  target_cnt    INTEGER NOT NULL CHECK (target_cnt >= 0),
  ontime_cnt    INTEGER NOT NULL CHECK (ontime_cnt >= 0 AND ontime_cnt <= target_cnt),
  PRIMARY KEY (service_month, center_id, customer_id)
);

-- 월별 비용·매출 원장. scope = 'ALL'(회사 전체) 또는 customer_id.
-- 6~10월은 세부 없이 회사 전체 revenue / opex 합계만, 11월은 고객별 revenue / labor / transport / other.
CREATE TABLE IF NOT EXISTS monthly_ledger (
  service_month TEXT NOT NULL CHECK (service_month GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]'),
  scope         TEXT NOT NULL,
  item          TEXT NOT NULL CHECK (item IN ('revenue','opex','labor','transport','other')),
  amount_krw    INTEGER NOT NULL CHECK (amount_krw >= 0),
  PRIMARY KEY (service_month, scope, item)
);

-- 8~10월 센터·고객 분해. **전부 가정값**이며 확정 표(monthly_ledger·monthly_ops)가 아니다: 둘을 섞지 않는다(AC-002, 확정값과 시나리오 분리).
-- 월별 revenue_krw·opex_krw 합계는 monthly_ledger 의 회사 합계(ALL)와 원 단위까지 같도록 seed 가 맞추고 테스트가 확인한다.
-- 비용 항목(인건비·운송비·기타)과 공통비는 나누지 않았다. 추세(정시율·이익)를 보는 용도다.
CREATE TABLE IF NOT EXISTS trend_assumption (
  service_month TEXT NOT NULL CHECK (service_month GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]'),
  center_id     TEXT NOT NULL REFERENCES center(center_id),
  customer_id   TEXT NOT NULL REFERENCES customer(customer_id),
  target_cnt    INTEGER NOT NULL CHECK (target_cnt > 0),
  ontime_cnt    INTEGER NOT NULL CHECK (ontime_cnt >= 0 AND ontime_cnt <= target_cnt),
  revenue_krw   INTEGER NOT NULL CHECK (revenue_krw >= 0),
  opex_krw      INTEGER NOT NULL CHECK (opex_krw >= 0),
  PRIMARY KEY (service_month, customer_id)
);

-- 고객사 재고(3PL 이 보관하는 고객 화물) 월별 수불. **전부 가정값**(단위 박스, 주문 건수와 단위가 다르다). 확정 표와 섞지 않는다.
-- 기초 + 입고 − 출고 = 기말, 이번 달 기초 = 지난달 기말 은 inventory.py 가 대사하고 어긋나면 invalid 로 드러낸다.
CREATE TABLE IF NOT EXISTS inventory_assumption (
  service_month TEXT NOT NULL CHECK (service_month GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]'),
  customer_id   TEXT NOT NULL REFERENCES customer(customer_id),
  opening_qty   INTEGER NOT NULL CHECK (opening_qty >= 0),
  inbound_qty   INTEGER NOT NULL CHECK (inbound_qty >= 0),
  outbound_qty  INTEGER NOT NULL CHECK (outbound_qty >= 0),
  ending_qty    INTEGER NOT NULL CHECK (ending_qty >= 0),
  PRIMARY KEY (service_month, customer_id)
);

-- 유효 계약 단가. valid_to 의 '9999-12-31' 은 종료일 없음. 양 끝 날짜 포함.
CREATE TABLE IF NOT EXISTS contract_rate (
  rate_id        INTEGER PRIMARY KEY,
  contract_id    TEXT NOT NULL,
  service        TEXT NOT NULL,
  direction      TEXT NOT NULL CHECK (direction IN ('sales','purchase')),
  unit           TEXT NOT NULL,
  unit_price_krw INTEGER NOT NULL CHECK (unit_price_krw >= 0),
  valid_from     TEXT NOT NULL,
  valid_to       TEXT NOT NULL DEFAULT '9999-12-31',
  CHECK (valid_from <= valid_to)
);
-- SQLite 에는 범위 배제 제약이 없어 트리거로 구현한다(같은 계약·서비스·방향에서 [from,to] 가 겹치면 거절).
CREATE TRIGGER IF NOT EXISTS contract_rate_no_overlap_ins BEFORE INSERT ON contract_rate
WHEN EXISTS (SELECT 1 FROM contract_rate r
             WHERE r.contract_id = NEW.contract_id AND r.service = NEW.service AND r.direction = NEW.direction
               AND r.valid_from <= NEW.valid_to AND r.valid_to >= NEW.valid_from)
BEGIN SELECT RAISE(ABORT, 'contract_rate: 적용일 중첩'); END;
CREATE TRIGGER IF NOT EXISTS contract_rate_no_overlap_upd BEFORE UPDATE ON contract_rate
WHEN EXISTS (SELECT 1 FROM contract_rate r
             WHERE r.rate_id <> NEW.rate_id
               AND r.contract_id = NEW.contract_id AND r.service = NEW.service AND r.direction = NEW.direction
               AND r.valid_from <= NEW.valid_to AND r.valid_to >= NEW.valid_from)
BEGIN SELECT RAISE(ABORT, 'contract_rate: 적용일 중첩'); END;

-- 서비스 실적(우리 쪽 WMS/TMS 기준 수량)
CREATE TABLE IF NOT EXISTS service_actual (
  actual_id    TEXT PRIMARY KEY,
  contract_id  TEXT NOT NULL,
  service      TEXT NOT NULL,
  direction    TEXT NOT NULL CHECK (direction IN ('sales','purchase')),
  service_date TEXT NOT NULL,
  unit         TEXT NOT NULL,
  qty          INTEGER NOT NULL CHECK (qty >= 0)
);

-- 청구 행(상대방 청구서). 청구액은 일부러 qty*단가와 같을 것을 강제하지 않는다: 틀린 청구서가 정산 검증의 대상이다.
CREATE TABLE IF NOT EXISTS billing_line (
  invoice_id         TEXT NOT NULL,
  line_no            INTEGER NOT NULL CHECK (line_no > 0),
  actual_id          TEXT REFERENCES service_actual(actual_id),
  direction          TEXT NOT NULL CHECK (direction IN ('sales','purchase')),
  service            TEXT NOT NULL,
  unit               TEXT NOT NULL,
  billed_qty         INTEGER NOT NULL CHECK (billed_qty >= 0),
  billed_unit_price  INTEGER CHECK (billed_unit_price IS NULL OR billed_unit_price >= 0),
  billed_amount_krw  INTEGER NOT NULL,
  PRIMARY KEY (invoice_id, line_no)
);

-- 환율 스냅샷(P1 대비). 원통화 금액과 환산액을 함께 보존한다.
CREATE TABLE IF NOT EXISTS fx_snapshot (
  fx_id           INTEGER PRIMARY KEY,
  snapshot_date   TEXT NOT NULL,
  currency        TEXT NOT NULL,
  rate_krw        REAL NOT NULL CHECK (rate_krw > 0),
  amount_orig     INTEGER NOT NULL,
  amount_krw      INTEGER NOT NULL,
  UNIQUE (snapshot_date, currency, amount_orig)
);

-- 주문. 시각은 ISO 문자열('YYYY-MM-DDTHH:MM:SS')이라 문자열 비교가 곧 시간 비교다.
CREATE TABLE IF NOT EXISTS orders (
  order_id          TEXT PRIMARY KEY,
  center_id         TEXT NOT NULL REFERENCES center(center_id),
  customer_id       TEXT NOT NULL REFERENCES customer(customer_id),
  planned_ship_date TEXT NOT NULL,
  cutoff_ts         TEXT NOT NULL,
  actual_ship_ts    TEXT,
  cancelled         INTEGER NOT NULL DEFAULT 0 CHECK (cancelled IN (0,1)),
  delay_cause       TEXT CHECK (delay_cause IS NULL OR delay_cause IN ('picking','packing','dispatch','unknown')),
  process           TEXT NOT NULL CHECK (process IN ('picking','packing','dispatch')),
  shift             TEXT NOT NULL CHECK (shift IN ('day','evening','night')),
  cause_status      TEXT NOT NULL CHECK (cause_status IN ('not_delayed','confirmed','unconfirmed')),
  CHECK (cancelled = 1 OR actual_ship_ts IS NOT NULL),
  CHECK ((delay_cause IS NULL) = (cause_status = 'not_delayed')),
  CHECK (delay_cause IS NULL OR cancelled = 0)
);
CREATE INDEX IF NOT EXISTS ix_orders_month ON orders(planned_ship_date, center_id, customer_id);

-- 감사 로그: 추가 전용(수정·삭제는 트리거가 거절). target/before_state/after_state/reason 은 검토 큐 처리 이력용 열이며
-- 기존 DB 는 db.init_schema 가 ALTER 로 열을 더한다(하위 호환: 옛 행은 이 열이 NULL).
CREATE TABLE IF NOT EXISTS audit_log (
  log_id       INTEGER PRIMARY KEY,
  ts           TEXT NOT NULL,
  actor        TEXT NOT NULL,
  action       TEXT NOT NULL,
  detail       TEXT,
  target       TEXT,
  before_state TEXT,
  after_state  TEXT,
  reason       TEXT
);
CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log: 추가 전용(수정 불가)'); END;
CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log: 추가 전용(삭제 불가)'); END;

-- ===== 글로벌 가상 운송 1건(이슈 #24, #25). 전부 가상이며 날짜·운임·통지 시각은 '가정값'(global_assumption 참조). =====
-- 확정값(확정 환율 fx_snapshot, 마감 손익 monthly_ledger)과 시나리오는 분리한다: 시나리오는 저장하지 않고 조회 시 계산만 한다.
CREATE TABLE IF NOT EXISTS shipment (
  shipment_id   TEXT PRIMARY KEY,
  origin        TEXT NOT NULL,
  destination   TEXT NOT NULL,
  partner_id    TEXT NOT NULL REFERENCES partner(partner_id),
  incoterm      TEXT NOT NULL CHECK (incoterm IN ('EXW','FCA','CPT','CIP','DAP','DPU','DDP','FAS','FOB','CFR','CIF')),
  planned_dep   TEXT NOT NULL,
  actual_dep    TEXT NOT NULL,
  planned_arr   TEXT NOT NULL,
  actual_arr    TEXT,
  due_date      TEXT NOT NULL,
  delay_reason  TEXT,
  revenue_eur   INTEGER NOT NULL CHECK (revenue_eur > 0),
  revenue_fx_id INTEGER REFERENCES fx_snapshot(fx_id),   -- 매출을 확정한 환율 스냅샷(확정값)
  CHECK (planned_dep < planned_arr),
  CHECK (actual_arr IS NULL OR actual_dep <= actual_arr)
);

-- 운송편: 원 운송편(original)과 대체 후보(alternate). dep/arr 는 그 편의 예정 일자. chosen=1 이 실제로 쓰기로 한 편.
CREATE TABLE IF NOT EXISTS shipment_leg (
  leg_id      TEXT PRIMARY KEY,
  shipment_id TEXT NOT NULL REFERENCES shipment(shipment_id),
  role        TEXT NOT NULL CHECK (role IN ('original','alternate')),
  partner_id  TEXT NOT NULL REFERENCES partner(partner_id),
  mode        TEXT NOT NULL CHECK (mode IN ('air','sea','express')),
  dep_date    TEXT NOT NULL,
  arr_date    TEXT NOT NULL,
  chosen      INTEGER NOT NULL DEFAULT 0 CHECK (chosen IN (0,1)),
  CHECK (dep_date < arr_date)
);

-- 대체편 추가 운임: 환율 효과와 합치지 않으려고 별도 행(KRW 정수)으로 둔다.
CREATE TABLE IF NOT EXISTS extra_freight (
  extra_id    INTEGER PRIMARY KEY,
  shipment_id TEXT NOT NULL REFERENCES shipment(shipment_id),
  leg_id      TEXT NOT NULL REFERENCES shipment_leg(leg_id),
  description TEXT NOT NULL,
  amount_krw  INTEGER NOT NULL CHECK (amount_krw > 0)
);

CREATE TABLE IF NOT EXISTS notification (
  notice_id   INTEGER PRIMARY KEY,
  shipment_id TEXT NOT NULL REFERENCES shipment(shipment_id),
  sent_ts     TEXT NOT NULL,
  channel     TEXT NOT NULL CHECK (channel IN ('email','phone','portal')),
  content     TEXT NOT NULL
);

-- 기획서에 없어 내가 정한 값 목록(화면에 '가정값'으로 표시하는 용도).
CREATE TABLE IF NOT EXISTS global_assumption (
  item  TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  basis TEXT NOT NULL
);
