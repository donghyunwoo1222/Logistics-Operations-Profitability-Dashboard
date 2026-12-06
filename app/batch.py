"""월마감 배치 코어(이슈 #15): CSV 읽기 → 데이터 품질 검증 → 검증 통과 행만 한 트랜잭션으로 DB 반영.

원칙
- 불량 행은 전체를 멈추지 않고 격리(quarantine)한다. 격리 행은 파일명·행 번호(헤더=1행)·규칙·사유로 보고한다.
- 검증은 전부 쓰기 전에 끝낸다. DB 에 이미 있는 키와 값이 다른 행은 덮어쓰지 않고 격리한다(conflict_existing).
- 주문과 월 실적은 (월·센터·고객) 묶음으로 함께 반영한다: 월 실적 행이 없거나 검증에서 떨어지면 그 묶음의 신규 주문도 보류(bundle_held)해
  KPI(월 실적)와 지연 상세(주문)가 서로 다른 건수를 말하지 않게 한다.
- 키 중복 검사는 월이 아니라 DB 전체 기준이다(다른 달에 이미 있는 order_id·청구 키는 conflict_existing 로 격리).
- 같은 파일을 다시 실행하면 모든 행이 unchanged 가 되어 DB 가 그대로다(멱등).
- 한 행은 처음 걸린 규칙 하나로만 격리한다(규칙별 건수 합 = 격리 행 수).
- 경계: 이 단계는 '파일이 깨졌는가'를 본다. '청구서가 계약과 다른가'(단가 누락·계약 단위 불일치·중복 청구)는
  정산 대조(app/settlement.py)와 검토 큐의 일이라, 형식이 맞는 그런 행은 일부러 통과시킨다.
shortcut: 행을 메모리에 모두 올린다(월 3만 행 수준). 수백만 행이면 청크 처리로 바꾼다.
"""
from __future__ import annotations

import csv
import json
import re
import time
from collections import Counter
from datetime import datetime

ORDER_COLS = ("order_id", "center_id", "customer_id", "planned_ship_date", "cutoff_ts", "actual_ship_ts",
              "cancelled", "delay_cause", "process", "shift", "cause_status")
OPS_COLS = ("service_month", "center_id", "customer_id", "target_cnt", "ontime_cnt")
BILLING_COLS = ("invoice_id", "line_no", "actual_id", "direction", "service", "unit", "billed_qty",
                "billed_unit_price", "billed_amount_krw", "currency")

UNITS = {"EA", "BOX", "PLT", "TRIP"}  # 허용 단위 코드. 이 밖의 값('개', 'ea ' 등)은 형식 오류
CURRENCY = "KRW"
RULES = {
    "missing_required": "필수값 누락", "invalid_format": "숫자·날짜 형식 오류", "invalid_code": "허용되지 않은 코드값",
    "unknown_ref": "존재하지 않는 센터·고객·실적 참조", "out_of_month": "마감 월 밖의 행",
    "range_violation": "범위 위반(0 ≤ 정시 ≤ 대상 등)", "flag_inconsistent": "지연 표시와 시각이 모순",
    "unit_invalid": "단위 코드 오류", "currency_mismatch": "통화 불일치(KRW 아님)",
    "duplicate_in_file": "파일 안 중복 키", "conflict_existing": "DB 의 기존 행과 값이 다름(덮어쓰지 않음)",
    "orders_mismatch": "월 실적 행이 주문 집계와 다름",
    "bundle_held": "월 실적 행이 없거나 격리돼 같은 월·센터·고객 묶음의 주문을 함께 보류"}
_INT = re.compile(r"-?\d+")
_TS = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")
_DATE = re.compile(r"\d{4}-\d\d-\d\d")


class _Bad(Exception):
    def __init__(self, rule, detail):
        self.rule, self.detail = rule, detail


def _int(v, name):
    if not _INT.fullmatch(v):
        raise _Bad("invalid_format", f"{name}='{v}' 정수가 아님")
    return int(v)


def _need(r, cols):
    miss = [c for c in cols if not r[c]]
    if miss:
        raise _Bad("missing_required", "비어 있음: " + ",".join(miss))


def _when(v, pat, name):
    try:
        if not pat.fullmatch(v):
            raise ValueError
        datetime.fromisoformat(v)
    except ValueError:
        raise _Bad("invalid_format", f"{name}='{v}' 날짜·시각 형식 오류") from None


def _read(path, cols):
    """(행 번호, 값 dict) 목록. 헤더에 필요한 열이 없으면 파일 전체가 쓸모없으므로 ValueError(치명)."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        rd = csv.DictReader(f)
        miss = [c for c in cols if c not in (rd.fieldnames or [])]
        if miss:
            raise ValueError(f"{path}: 헤더에 열이 없음: {','.join(miss)}")
        return [(i, {c: (r.get(c) or "").strip() for c in cols}) for i, r in enumerate(rd, start=2)]


def _order(r, month, ref):
    cancelled = r["cancelled"]
    _need(r, [c for c in ORDER_COLS if c not in ("actual_ship_ts", "delay_cause")] +
          ([] if cancelled == "1" else ["actual_ship_ts"]))
    _when(r["planned_ship_date"], _DATE, "planned_ship_date")
    _when(r["cutoff_ts"], _TS, "cutoff_ts")
    if r["actual_ship_ts"]:
        _when(r["actual_ship_ts"], _TS, "actual_ship_ts")
    for col, ok in (("cancelled", {"0", "1"}), ("process", {"picking", "packing", "dispatch"}),
                    ("shift", {"day", "evening", "night"}),
                    ("cause_status", {"not_delayed", "confirmed", "unconfirmed"}),
                    ("delay_cause", {"", "picking", "packing", "dispatch", "unknown"})):
        if r[col] not in ok:
            raise _Bad("invalid_code", f"{col}='{r[col]}'")
    if ref["customers"].get(r["customer_id"]) != r["center_id"]:
        raise _Bad("unknown_ref", f"센터·고객 조합 없음: {r['center_id']}/{r['customer_id']}")
    if r["planned_ship_date"][:7] != month:
        raise _Bad("out_of_month", f"planned_ship_date={r['planned_ship_date']} (마감월 {month})")
    late = bool(r["actual_ship_ts"]) and r["actual_ship_ts"] > r["cutoff_ts"]
    if (r["delay_cause"] == "") != (r["cause_status"] == "not_delayed") or (cancelled == "1" and r["delay_cause"]) \
            or (cancelled == "0" and late != bool(r["delay_cause"])):
        raise _Bad("flag_inconsistent", f"actual={r['actual_ship_ts']} cutoff={r['cutoff_ts']} "
                                        f"delay_cause='{r['delay_cause']}' status={r['cause_status']}")
    t = tuple(r[c] or None for c in ORDER_COLS)
    return t[:6] + (int(cancelled),) + t[7:]


def _ops(r, month, ref):
    _need(r, OPS_COLS)
    target, on = _int(r["target_cnt"], "target_cnt"), _int(r["ontime_cnt"], "ontime_cnt")
    if not (0 <= on <= target):
        raise _Bad("range_violation", f"정시 {on} / 대상 {target} (0 ≤ 정시 ≤ 대상 이어야 함)")
    if r["service_month"] != month:
        raise _Bad("out_of_month", f"service_month={r['service_month']} (마감월 {month})")
    if ref["customers"].get(r["customer_id"]) != r["center_id"]:
        raise _Bad("unknown_ref", f"센터·고객 조합 없음: {r['center_id']}/{r['customer_id']}")
    return (r["service_month"], r["center_id"], r["customer_id"], target, on)


def _billing(r, month, ref):
    _need(r, [c for c in BILLING_COLS if c != "billed_unit_price"])  # 단가 없는 청구행은 정산 대조가 다룬다
    line, qty = _int(r["line_no"], "line_no"), _int(r["billed_qty"], "billed_qty")
    amt = _int(r["billed_amount_krw"], "billed_amount_krw")
    price = _int(r["billed_unit_price"], "billed_unit_price") if r["billed_unit_price"] else None
    if line <= 0 or qty < 0 or (price is not None and price < 0):
        raise _Bad("range_violation", f"line_no={line} qty={qty} price={price}")
    if r["direction"] not in ("sales", "purchase"):
        raise _Bad("invalid_code", f"direction='{r['direction']}'")
    if r["currency"] != CURRENCY:
        raise _Bad("currency_mismatch", f"currency='{r['currency']}' (원화 {CURRENCY} 만 인입)")
    if r["unit"] not in UNITS:
        raise _Bad("unit_invalid", f"unit='{r['unit']}' (허용 {','.join(sorted(UNITS))})")
    if r["actual_id"] not in ref["actuals"]:
        raise _Bad("unknown_ref", f"actual_id='{r['actual_id']}' 서비스 실적 없음")
    if ref["actuals"][r["actual_id"]][:7] != month:
        raise _Bad("out_of_month", f"실적 제공일 {ref['actuals'][r['actual_id']]} (마감월 {month})")
    return (r["invoice_id"], line, r["actual_id"], r["direction"], r["service"], r["unit"], qty, price, amt)


def _screen(rows, check, keyof, existing, name, month, ref, bad):
    """행 검증 → (신규 행, unchanged 수). 격리는 bad 에 쌓는다."""
    new, unchanged, seen = [], 0, set()
    for no, r in rows:
        try:
            t = check(r, month, ref)
            k = keyof(t)
            if k in seen:
                raise _Bad("duplicate_in_file", f"키 {k} 가 앞선 행과 중복(먼저 들어온 행이 원본)")
            if k in existing and existing[k] != t:
                raise _Bad("conflict_existing", f"키 {k}: DB={existing[k]} 파일={t}")
        except _Bad as e:
            bad.append({"file": name, "row": no, "rule": e.rule, "detail": e.detail,
                        "raw": json.dumps(r, ensure_ascii=False)})
            continue
        seen.add(k)
        if k in existing:
            unchanged += 1
        else:
            new.append((no, t))
    return new, unchanged


def _existing(conn, sql, ids, key):
    """파일에 나온 id 만 DB 전체에서 조회한다(SQLite 변수 개수 한도를 피해 500개씩)."""
    ids, out = sorted(set(ids)), {}
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        out.update({key(r): tuple(r) for r in conn.execute(sql % ",".join("?" * len(part)), part)})
    return out


def run_batch(conn, month, orders=None, ops=None, billing=None, actor="batch"):
    """CSV 경로 3개(생략 가능)를 검증·반영하고 결과 dict 를 돌려준다. 헤더 오류 등은 ValueError."""
    t0 = time.perf_counter()
    ok_keys = set()
    ref = {"customers": {r[0]: r[1] for r in conn.execute("SELECT customer_id, center_id FROM customer")},
           "actuals": {r[0]: r[1] for r in conn.execute("SELECT actual_id, service_date FROM service_actual")}}
    bad, files, plan = [], {}, {}
    data = {name: _read(p, cols) for name, p, cols in (("orders", orders, ORDER_COLS), ("ops", ops, OPS_COLS),
                                                      ("billing", billing, BILLING_COLS)) if p}
    ex_orders = {r[0]: tuple(r) for r in conn.execute(
        f"SELECT {','.join(ORDER_COLS)} FROM orders WHERE substr(planned_ship_date,1,7)=?", (month,))}
    new_o = []
    if "orders" in data:
        ex_all = _existing(conn, f"SELECT {','.join(ORDER_COLS)} FROM orders WHERE order_id IN (%s)",
                           [r["order_id"] for _, r in data["orders"]], lambda r: r[0])
        new_o, un = _screen(data["orders"], _order, lambda t: t[0], ex_all, "orders.csv", month, ref, bad)
        files["orders"] = {"rows": len(data["orders"]), "inserted": len(new_o), "unchanged": un}
        plan["orders"] = [t for _, t in new_o]
    if "ops" in data:  # 월 실적은 주문(DB + 이번 파일 신규 행)에서 다시 센 값과 같을 때만 반영한다
        final = {**ex_orders, **{t[0]: t for _, t in new_o}}
        n, ontime = Counter(), Counter()
        for t in final.values():
            if t[6] == 0:
                n[(t[1], t[2])] += 1
                ontime[(t[1], t[2])] += t[5] <= t[4]
        ex_ops = {(r[1], r[2]): tuple(r) for r in conn.execute(
            f"SELECT {','.join(OPS_COLS)} FROM monthly_ops WHERE service_month=?", (month,))}
        screened, _ = _screen(data["ops"], _ops, lambda t: (t[1], t[2]), {}, "ops.csv", month, ref, bad)
        good = []
        for no, t in screened:
            k = (t[1], t[2])
            if (t[3], t[4]) != (n[k], ontime[k]):
                bad.append({"file": "ops.csv", "row": no, "rule": "orders_mismatch", "raw": "",
                            "detail": f"월 실적 대상/정시 {t[3]}/{t[4]} ≠ 주문 집계 {n[k]}/{ontime[k]}"})
            else:
                good.append(t)
        plan["ops"] = [t for t in good if ex_ops.get((t[1], t[2])) != t]
        ok_keys = {(t[1], t[2]) for t in good}
        files["ops"] = {"rows": len(data["ops"]), "inserted": sum((t[1], t[2]) not in ex_ops for t in plan["ops"]),
                        "updated": sum((t[1], t[2]) in ex_ops for t in plan["ops"]),
                        "unchanged": len(good) - len(plan["ops"])}
    if new_o:  # 월 실적 행이 통과한 묶음의 주문만 반영한다(ops 파일이 없으면 통과한 묶음이 없다)
        ok_keys = ok_keys if "ops" in data else set()
        keep = []
        for no, t in new_o:
            if (t[1], t[2]) in ok_keys:
                keep.append((no, t))
            else:
                bad.append({"file": "orders.csv", "row": no, "rule": "bundle_held",
                            "raw": json.dumps({c: "" if v is None else str(v) for c, v in zip(ORDER_COLS, t)}, ensure_ascii=False),
                            "detail": f"월 실적 행이 없거나 격리됨: {month}/{t[1]}/{t[2]} 묶음의 주문은 월 실적과 함께 반영한다"})
        new_o = keep
        files["orders"]["inserted"] = len(new_o)
        plan["orders"] = [t for _, t in new_o]
    if "billing" in data:
        ex_b = _existing(conn, f"SELECT {','.join(BILLING_COLS[:-1])} FROM billing_line WHERE invoice_id IN (%s)",
                         [r["invoice_id"] for _, r in data["billing"]], lambda r: (r[0], r[1]))
        new_b, un = _screen(data["billing"], _billing, lambda t: (t[0], t[1]), ex_b, "billing.csv", month, ref, bad)
        files["billing"] = {"rows": len(data["billing"]), "inserted": len(new_b), "unchanged": un}
        plan["billing"] = [t for _, t in new_b]
    for name, f in files.items():
        f["quarantined"] = sum(b["file"] == f"{name}.csv" for b in bad)
        assert f["rows"] == f["inserted"] + f.get("updated", 0) + f["unchanged"] + f["quarantined"], name
    bad.sort(key=lambda b: (b["file"], b["row"]))
    t1 = time.perf_counter()
    with conn:  # 한 트랜잭션: 중간에 실패하면 전부 되돌린다
        conn.executemany(f"INSERT INTO orders ({','.join(ORDER_COLS)}) VALUES ({','.join('?' * len(ORDER_COLS))})",
                         plan.get("orders", []))
        conn.executemany(f"INSERT OR REPLACE INTO monthly_ops ({','.join(OPS_COLS)}) VALUES (?,?,?,?,?)",
                         plan.get("ops", []))
        conn.executemany("INSERT INTO billing_line (invoice_id,line_no,actual_id,direction,service,unit,billed_qty,"
                         "billed_unit_price,billed_amount_krw) VALUES (?,?,?,?,?,?,?,?,?)", plan.get("billing", []))
        conn.execute("INSERT INTO audit_log (ts,actor,action,detail,target) VALUES (?,?,?,?,?)",
                     (datetime.now().isoformat(timespec="seconds"), actor, "close.run",
                      json.dumps({"files": files, "quarantined": len(bad)}, ensure_ascii=False), month))
    t2 = time.perf_counter()
    return {"month": month, "files": files, "quarantine": bad,
            "rule_counts": dict(Counter(b["rule"] for b in bad)),
            "timing_ms": {"validate": round((t1 - t0) * 1000, 1), "apply": round((t2 - t1) * 1000, 1)}}
