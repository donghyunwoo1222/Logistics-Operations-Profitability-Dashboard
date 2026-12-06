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
