"""결정적 seed 생성기(전부 가상 데이터). `python -m app.seed [db경로]`.

숫자를 하드코딩해 화면에 박는 대신, 2026-11 주문 27,000건을 만들어 두고 집계하면 기획서 숫자가 나오게 한다.
같은 SEED 로 몇 번을 돌려도 DB 내용이 같다(seed 는 기존 행을 지우고 다시 넣는다).

가정값(기획서에 없어 내가 정한 것. 합계가 기획서와 맞는 한도에서만 정함):
- 지연 원인 배분: C센터 615건의 원인 합(피킹240/포장165/배차130/미확인80)을 고객 C(216)·D(399)에
  지연 건수 비율대로 나눠 반올림했다. D에만 특정 원인을 몰아주면 'D 적자의 이유'처럼 읽히므로 일부러 비례 배분.
  고객 D의 적자와 지연은 서로 독립으로 생성한다(인과 가정 없음).
- A센터(240건)·B센터(136건) 지연 원인은 피킹 40% / 포장 25% / 배차 20% / 미확인 15% 로 가정(기획서에 분포 없음).
- 교대조: 주간 50 / 저녁 35 / 야간 15 % 가중 무작위. 지연 여부와 독립.
- 마감시각: 교대조별 고정(주간 12:00 / 저녁 18:00 / 야간 23:00), 예정 출고일은 11월의 일요일을 뺀 날 중 균등.
- 실제 출고시각: 정시 주문은 마감 5~360분 전, 지연 주문은 마감 5~480분 후. 정시 = 취소 아님 AND 실제<=마감.
- 공정(process): 지연 주문은 원인 공정(미확인은 무작위), 정시 주문은 무작위.
- 취소 주문은 만들지 않았다(대상 27,000 = 주문 행 27,000). 취소 컬럼은 스키마 검증용으로만 존재.
- 정산 예제는 실적 합계와 독립이다. 단가·수량은 가정값이며 청구액 11,900,000 / 2,600,000 은 기획서 값.
"""
import random
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from app import db

SEED = 20261106
MONTH = "2026-11"
M = 1_000_000  # 백만원 -> 원

# (센터, 고객, 대상, 지연, {원인: 건수})
GROUPS = [
    ("A", "A", 12000, 240, {"picking": 96, "packing": 60, "dispatch": 48, "unknown": 36}),
    ("B", "B", 8500, 136, {"picking": 54, "packing": 34, "dispatch": 27, "unknown": 21}),
    ("C", "C", 3600, 216, {"picking": 84, "packing": 58, "dispatch": 46, "unknown": 28}),
    ("C", "D", 2900, 399, {"picking": 156, "packing": 107, "dispatch": 84, "unknown": 52}),
]
# 11월 고객별 직접 귀속 (매출, 인건비, 운송비, 기타) 백만원. A·B 는 공통비를 뺀 값이다.
NOV_LEDGER = {"A": (170, 40, 55, 41), "B": (132, 38, 45, 20), "C": (110, 34, 40, 22), "D": (70, 33, 40, 12)}
# 11월 센터 공통비 (센터, 항목, 백만원). 직접 귀속에서 뺀 만큼을 여기 넣어 11월 합계(인건비 150·기타 98)와
# 고객별 비용은 그대로다. A·B 는 고객이 하나라 배부 결과가 자명하다.
# C 센터에는 일부러 넣지 않았다: tests/test_alloc.py 가 COMMON:C 행을 직접 넣어 다중 고객 배부(C:D 3600:2900)를 검증한다.
COMMON_LEDGER = [("A", "labor", 5), ("B", "other", 3)]

# 6~10월 회사 전체 (매출, 운영비) 백만원
OLD_LEDGER = {"2026-06": (365, 310), "2026-07": (382, 322), "2026-08": (400, 338),
              "2026-09": (425, 360), "2026-10": (445.5, 385.5)}

# 8~10월 센터·고객 분해(**전부 가정**, trend_assumption 표). 확정 표가 아니라 monthly_ledger/monthly_ops 에는 넣지 않는다(AC-002).
# (월, 센터, 고객, 정시 대상 건수, 정시 건수, 매출, 운영비 백만원). 월별 매출·운영비 합계는 OLD_LEDGER 와 같고 테스트가 확인한다.
# 추세 모양은 보여 주기 위한 가정이다: A·B 정시율은 거의 평탄, C센터는 완만히 하락. 고객 D 이익은 일부러 정시율과 따로 움직이게
# 했다(8월 -6, 9월 +1, 10월 -4). 지연이 적자의 원인이라는 인과를 만들지 않기 위해서다.
TREND_ASSUMED = [
    ("2026-08", "A", "A", 11800, 11564, 142, 116), ("2026-08", "B", "B", 8200, 8069, 112, 90),
    ("2026-08", "C", "C", 3500, 3255, 86, 66), ("2026-08", "C", "D", 2800, 2604, 60, 66),
    ("2026-09", "A", "A", 11900, 11662, 152, 124), ("2026-09", "B", "B", 8300, 8167, 118, 98),
    ("2026-09", "C", "C", 3550, 3266, 94, 78), ("2026-09", "C", "D", 2850, 2622, 61, 60),
    ("2026-10", "A", "A", 11950, 11711, 160, 130), ("2026-10", "B", "B", 8400, 8266, 124, 105),
    ("2026-10", "C", "C", 3600, 3276, 100.5, 85.5), ("2026-10", "C", "D", 2900, 2639, 61, 65),
]

# 고객사 재고 수불(**전부 가정**, inventory_assumption 표, 단위 박스). 6~11월.
# 고객: (6월 기초, [월별 출고], [월별 기말]). 입고 = 기말 − 기초 + 출고 로 만들어 수불이 항상 맞는다.
# 모양은 계획 지표를 보여 주기 위한 가정이다: A 안정, B 재고 누적(재고 일수 높음), C 출고 증가·재고 감소(보충 시점), D 출고 들쭉날쭉(예측 오차 큼).
# 손익·지연 자료와 인과로 엮지 않았다.
INV_MONTHS = ["2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11"]
INVENTORY_ASSUMED = {
    "A": (23500, [28000, 28500, 29000, 29500, 30000, 30500], [24000, 24500, 25000, 25200, 25500, 26000]),
    "B": (28000, [19000, 19500, 19800, 20000, 20200, 20500], [30000, 33000, 36000, 38000, 40000, 42000]),
    "C": (8200, [9000, 9500, 10000, 11000, 12000, 13500], [8000, 7800, 7500, 7000, 6500, 6000]),
    "D": (8800, [7000, 9800, 6200, 10500, 6800, 9900], [9000, 8500, 9200, 8800, 9100, 8700]),
}


def _inventory_rows():
    rows = []
    for cust, (opening, outs, ends) in INVENTORY_ASSUMED.items():
        for month, out, end in zip(INV_MONTHS, outs, ends):
            rows.append((month, cust, opening, end - opening + out, out, end))
            opening = end
    return rows


SHIFTS = ["day", "evening", "night"]
SHIFT_W = [50, 35, 15]
CUTOFF_HOUR = {"day": 12, "evening": 18, "night": 23}
PROCESSES = ["picking", "packing", "dispatch"]

# 정산 예제에 심은 오류(정답표). 건수는 상수로 문서화하고 테스트가 DB 와 대조한다.
PLANTED_ERRORS = [
    ("INV-S-202611", 7, "missing_rate"), ("INV-S-202611", 8, "missing_rate"),      # 계약에 없는 서비스(단가 누락)
    ("INV-S-202611", 9, "unit_mismatch"), ("INV-S-202611", 10, "unit_mismatch"),  # 계약 EA, 청구 BOX
    ("INV-S-202611-R", 1, "duplicate"), ("INV-S-202611-R", 2, "duplicate"),       # 같은 실적을 다른 청구서로 또 청구
    ("INV-S-202611-R", 3, "duplicate"),
]
PLANTED_COUNTS = {"missing_rate": 2, "unit_mismatch": 2, "duplicate": 3}

_TABLES = ["inventory_assumption", "trend_assumption","notification", "extra_freight", "shipment_leg", "shipment", "global_assumption", "billing_line", "service_actual", "contract_rate", "orders", "monthly_ops",
           "monthly_ledger", "fx_snapshot", "partner", "customer", "center"]


def _orders(rng):
    days = [date(2026, 11, d) for d in range(1, 31) if date(2026, 11, d).weekday() != 6]
    rows = []
    for center, cust, n, n_late, causes in GROUPS:
        assert sum(causes.values()) == n_late
        late_idx = rng.sample(range(n), n_late)
        late_causes = [c for c, k in causes.items() for _ in range(k)]
        rng.shuffle(late_causes)
        cause_of = dict(zip(late_idx, late_causes))
        for i in range(n):
            shift = rng.choices(SHIFTS, SHIFT_W)[0]
            day = rng.choice(days)
            cutoff = datetime(day.year, day.month, day.day, CUTOFF_HOUR[shift])
            cause = cause_of.get(i)
            if cause:
                actual = cutoff + timedelta(minutes=rng.randint(5, 480))
                process = cause if cause != "unknown" else rng.choice(PROCESSES)
                status = "unconfirmed" if cause == "unknown" else "confirmed"
            else:
                actual = cutoff - timedelta(minutes=rng.randint(5, 360))
                process, status = rng.choice(PROCESSES), "not_delayed"
            rows.append((f"{center}{cust}-{MONTH.replace('-', '')}-{i + 1:05d}", center, cust, day.isoformat(),
                         cutoff.isoformat(), actual.isoformat(), 0, cause, process, shift, status))
    return rows


def _settlement(conn):
    rates = [("CT-S1", "outbound", "sales", "EA", 1100, "2026-01-01", "2026-10-31"),
             ("CT-S1", "outbound", "sales", "EA", 1200, "2026-11-01", "9999-12-31"),
             ("CT-P1", "transport", "purchase", "TRIP", 2500, "2026-01-01", "9999-12-31")]
    conn.executemany("INSERT INTO contract_rate (contract_id,service,direction,unit,unit_price_krw,valid_from,valid_to)"
                     " VALUES (?,?,?,?,?,?,?)", rates)
    # (actual_id, contract, service, direction, unit, qty)
    acts = [("ACT-S-BASE", "CT-S1", "outbound", "sales", "EA", 10000),
            ("ACT-P-BASE", "CT-P1", "transport", "purchase", "TRIP", 1000)]
    acts += [(f"ACT-S-N{i}", "CT-S1", "outbound", "sales", "EA", q) for i, q in enumerate([120, 150, 180, 200, 240], 1)]
    acts += [("ACT-S-ST1", "CT-S1", "storage", "sales", "PLT", 300), ("ACT-S-ST2", "CT-S1", "storage", "sales", "PLT", 450),
             ("ACT-S-U1", "CT-S1", "outbound", "sales", "EA", 100), ("ACT-S-U2", "CT-S1", "outbound", "sales", "EA", 150)]
    conn.executemany("INSERT INTO service_actual VALUES (?,?,?,?,'2026-11-30',?,?)", acts)
    # (invoice, line, actual, direction, service, unit, qty, price, amount)
    lines = [("INV-S-202611", 1, "ACT-S-BASE", "sales", "outbound", "EA", 10000, 1200, 11_900_000),  # 기대 12,000,000
             ("INV-P-202611", 1, "ACT-P-BASE", "purchase", "transport", "TRIP", 1000, 2500, 2_600_000)]  # 기대 2,500,000
    for i, q in enumerate([120, 150, 180, 200, 240], 1):
        lines.append(("INV-S-202611", i + 1, f"ACT-S-N{i}", "sales", "outbound", "EA", q, 1200, q * 1200))
    lines += [("INV-S-202611", 7, "ACT-S-ST1", "sales", "storage", "PLT", 300, None, 270_000),
              ("INV-S-202611", 8, "ACT-S-ST2", "sales", "storage", "PLT", 450, None, 405_000),
              ("INV-S-202611", 9, "ACT-S-U1", "sales", "outbound", "BOX", 10, 1200, 12_000),
              ("INV-S-202611", 10, "ACT-S-U2", "sales", "outbound", "BOX", 15, 1200, 18_000)]
    for i in range(1, 4):  # N1~N3 재청구
        q = [120, 150, 180][i - 1]
        lines.append(("INV-S-202611-R", i, f"ACT-S-N{i}", "sales", "outbound", "EA", q, 1200, q * 1200))
    conn.executemany("INSERT INTO billing_line VALUES (?,?,?,?,?,?,?,?,?)", lines)


# 글로벌 가상 운송 1건. 값은 모두 가정(docs/GLOBAL_CASE.md). 11월 집계에는 더하지 않는 독립 예제.
GLOBAL_SHIPMENT_ID = "GL-2026-0001"
GLOBAL_ASSUMPTIONS = [
    ("planned_dep", "2026-11-20", "선적 예정일(기획서에는 '3일 지연'만 있음)"),
    ("actual_dep", "2026-11-23", "예정일 +3일. 지연 일수는 두 날짜 차이로 계산"),
    ("original_leg_transit", "3일 (11-20 -> 11-23 예정)", "허브 경유 혼재 항공 가정"),
    ("due_date", "2026-11-24", "납기. 원 운송편에 여유 1일만 두었다고 가정"),
    ("alternate_leg", "직항 특송 11-23 출발 -> 11-24 도착", "대체편 후보 1건 가정"),
    ("extra_freight_krw", "1200000", "대체편 추가 운임 KRW 1,200,000. 환율 효과와 별도 행"),
    ("confirmed_rate_krw_per_eur", "1500", "확정 환율(기획서). 기준일 2026-11-20 은 가정"),
    ("delay_reason", "수출 서류 보완(보완 가능한 서류 보류)", "지연 사유는 가정"),
    ("incoterm", "DAP 프랑크푸르트", "도착지 인도 조건 가정(수입통관·관세는 매수인 몫)"),
    ("notification_times", "11-20 15:00 / 11-21 10:00 / 11-21 16:30 / 11-24 14:00", "고객 통지 시각·내용은 가정"),
]


def _global_case(conn):
    conn.executemany("INSERT INTO partner VALUES (?,?,?)", [("P3", "가상 항공 포워더 GL-Air", "transport"),
                                                           ("P4", "가상 특송사 GL-Express", "transport")])
    fx_id = conn.execute("INSERT INTO fx_snapshot (snapshot_date,currency,rate_krw,amount_orig,amount_krw) "
                         "VALUES ('2026-11-20','EUR',1500,2000,3000000)").lastrowid
    sid = GLOBAL_SHIPMENT_ID
    conn.execute("INSERT INTO shipment VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (sid, "KR-ICN", "DE-FRA", "P3", "DAP", "2026-11-20", "2026-11-23", "2026-11-23", "2026-11-24",
                  "2026-11-24", "수출 서류 보완(보완 가능한 서류 보류)", 2000, fx_id))
    conn.executemany("INSERT INTO shipment_leg VALUES (?,?,?,?,?,?,?,?)", [
        ("GL-L1", sid, "original", "P3", "air", "2026-11-20", "2026-11-23", 0),
        ("GL-L2", sid, "alternate", "P4", "express", "2026-11-23", "2026-11-24", 1)])
    conn.execute("INSERT INTO extra_freight (shipment_id,leg_id,description,amount_krw) VALUES (?,?,?,?)",
                 (sid, "GL-L2", "대체편(직항 특송) 추가 운임", 1_200_000))
    conn.executemany("INSERT INTO notification (shipment_id,sent_ts,channel,content) VALUES (?,?,?,?)", [
        (sid, "2026-11-20T15:00:00", "email", "수출 서류 보완으로 선적이 11-23 출발(3일 지연)로 바뀝니다. 원 운송편 기준 도착은 11-26 예상이며 납기 11-24보다 늦습니다. 대체편을 확인해 곧 다시 안내드리겠습니다."),
        (sid, "2026-11-21T10:00:00", "email", "대체편(직항 특송, 11-23 출발·11-24 도착)이면 납기를 맞출 수 있습니다. 추가 운임 KRW 1,200,000은 별도 청구되며 승인을 요청드립니다."),
        (sid, "2026-11-21T16:30:00", "phone", "고객 승인 확인. 대체편으로 확정했습니다."),
        (sid, "2026-11-24T14:00:00", "portal", "독일 도착지 인도가 완료되었습니다.")])
    conn.executemany("INSERT INTO global_assumption VALUES (?,?,?)", GLOBAL_ASSUMPTIONS)


def seed(conn):
    """DB 를 비우고 seed 를 다시 넣는다(멱등). 호출 전에 db.init_schema 가 되어 있어야 한다."""
    with conn:
        for t in _TABLES:
            conn.execute(f"DELETE FROM {t}")
        conn.executemany("INSERT INTO center VALUES (?,?)", [("A", "A센터"), ("B", "B센터"), ("C", "C센터")])
        conn.executemany("INSERT INTO customer VALUES (?,?,?)",
                         [("A", "고객 A", "A"), ("B", "고객 B", "B"), ("C", "고객 C", "C"), ("D", "고객 D", "C")])
        conn.executemany("INSERT INTO partner VALUES (?,?,?)",
                         [("P1", "가상운송사 1", "transport"), ("P2", "가상창고사 1", "warehouse")])
        conn.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?,?,?)", _orders(random.Random(SEED)))
        conn.execute(f"""INSERT INTO monthly_ops
            SELECT '{MONTH}', center_id, customer_id, COUNT(*), SUM(actual_ship_ts <= cutoff_ts)
            FROM orders WHERE cancelled = 0 GROUP BY center_id, customer_id""")
        for cust, vals in NOV_LEDGER.items():
            for item, v in zip(("revenue", "labor", "transport", "other"), vals):
                conn.execute("INSERT INTO monthly_ledger VALUES (?,?,?,?)", (MONTH, cust, item, round(v * M)))
        for center, item, v in COMMON_LEDGER:
            conn.execute("INSERT INTO monthly_ledger VALUES (?,?,?,?)", (MONTH, f"COMMON:{center}", item, round(v * M)))
        for month, (rev, opex) in OLD_LEDGER.items():
            conn.execute("INSERT INTO monthly_ledger VALUES (?,'ALL','revenue',?)", (month, int(rev * M)))
            conn.execute("INSERT INTO monthly_ledger VALUES (?,'ALL','opex',?)", (month, int(opex * M)))
        conn.executemany("INSERT INTO trend_assumption VALUES (?,?,?,?,?,?,?)",
                         [(m, ce, cu, t, o, round(rev * M), round(opx * M)) for m, ce, cu, t, o, rev, opx in TREND_ASSUMED])
        conn.executemany("INSERT INTO inventory_assumption VALUES (?,?,?,?,?,?)", _inventory_rows())
        _settlement(conn)
        _global_case(conn)
        # 감사 로그는 지울 수 없으므로 seed 가 비우지 않는다. 표지 행은 한 번만 넣는다.
        conn.execute("INSERT INTO audit_log (ts,actor,action,detail) SELECT '2026-12-06T00:00:00','seed','seed',? "
                     "WHERE NOT EXISTS (SELECT 1 FROM audit_log WHERE action='seed')", (f"SEED={SEED}",))


def export_sample_csv(conn, out_dir, month=MONTH):
    """WMS(주문·월 실적)와 ERP(청구행) 출력 형식을 가정한 샘플 CSV 3개를 만든다(docs/IMPORT_FORMAT.md)."""
    import csv
    from app import batch
    out = Path(out_dir); out.mkdir(parents=True, exist_ok=True)
    q = {"orders": ("SELECT * FROM orders WHERE substr(planned_ship_date,1,7)=? ORDER BY order_id", batch.ORDER_COLS),
         "ops": ("SELECT * FROM monthly_ops WHERE service_month=? ORDER BY center_id, customer_id", batch.OPS_COLS),
         "billing": ("SELECT b.*, 'KRW' AS currency FROM billing_line b JOIN service_actual a USING(actual_id) "
                     "WHERE substr(a.service_date,1,7)=? ORDER BY invoice_id, line_no", batch.BILLING_COLS)}
    for name, (sql, cols) in q.items():
        with open(out / f"{name}.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(cols)
            w.writerows([tuple("" if r[c] is None else r[c] for c in cols) for r in conn.execute(sql, (month,))])
    return out


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else "data/logistics.db"
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    c = db.connect(path)
    db.init_schema(c)
    seed(c)
    print("seeded", path, c.execute("SELECT COUNT(*) FROM orders").fetchone()[0], "orders")
    if path != ":memory:":
        print("sample csv:", export_sample_csv(c, Path(path).parent / "import" / MONTH))
