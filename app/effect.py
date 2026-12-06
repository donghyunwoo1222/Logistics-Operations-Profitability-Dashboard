"""자동화 효과 측정 계산 계층(이슈 #31, AX-5). 화면은 이 모듈의 반환값만 렌더한다.

효과 수치는 '가정'과 '실측'을 섞지 않는다. 결과 data 에 둘을 따로 담는다.
- assumptions: 사람이 손으로 하면 걸린다고 *가정한* 값(건당 분, 시급, 자동화 운영비). 출처가 있는 통계가 아니다.
  화면에서 바꿀 수 있게 입력으로 받고, 기본값은 DEFAULT_ASSUMPTIONS 한 곳에만 둔다(docs/EFFECT_ASSUMPTIONS.md).
- measured: 이 코드를 실제로 실행해 잰 값(자동화 처리 시간, 처리 건수, 심어둔 오류 탐지). 실행마다 조금씩 달라진다.
산식(모듈별): 수작업 분 = 건수 × 건당 분,  절감 시간 = 수작업 시간 − 자동 처리 시간(실측 물량과 같을 때 실측, 물량을 바꾸면 비례 환산한 '추정'),
            월 절감 비용 = Σ 절감 시간 × 시급 − 자동화 운영비(가정),  연 환산 = 월 × 12(계절성·증감 없음 가정).
모든 데이터는 가상이다. 이 수치는 '가정 기반 시뮬레이션'이며 실제 절감 실적이 아니다.
shortcut: 월 건수는 이번 달 실측 건수를 그대로 쓴다(월별 변동 없음). 달마다 다르면 입력으로 덮어쓴다.
"""
from __future__ import annotations

import copy
import csv
import gc
import io
import platform
import sqlite3
import statistics
import tempfile
import time
from contextlib import redirect_stdout
from pathlib import Path

from app import close, db, review_queue, seed, severity
from app.calc import invalid, ok

MONTH = seed.MONTH
CENTER = "C"
DISCLAIMER = "가상 데이터 기준의 가정 기반 시뮬레이션입니다. 실제 업무 시간·비용 절감 실적이 아닙니다."
MONTHS_PER_YEAR = 12

# ---- 가정값(전부 출처 없는 임의 값이다. 사용자가 입력으로 바꾼다) ------------------------------------
# units_per_month=None 이면 이번 실행에서 실측한 건수를 쓴다. 숫자를 넣으면 그 값으로 덮어쓴다.
DEFAULT_ASSUMPTIONS = {
    "wage_krw_per_hour": 25_000,          # 가정: 담당자 시급(원). 실제 인건비 아님
    "automation_cost_krw_month": 50_000,  # 가정: 자동화 운영·점검에 드는 월 비용(원) = 2시간 × 시급
    "modules": {
        "ax1": {"label": "AX-1 월마감 취합·검산", "unit": "1,000행", "minutes_per_unit": 5.0, "units_per_month": None},
        "ax2": {"label": "AX-2 정산 대조", "unit": "청구행", "minutes_per_unit": 1.0, "units_per_month": None},
        "ax3": {"label": "AX-3 지연 원인 분류·통지", "unit": "지연 건", "minutes_per_unit": 4.0, "units_per_month": None},
    },
}
# 입력 허용 범위(범위 밖은 invalid). 0·음수 시급처럼 결과가 의미 없어지는 값을 거절한다.
LIMITS = {"wage_krw_per_hour": (1, 1_000_000), "automation_cost_krw_month": (0, 100_000_000),
          "minutes_per_unit": (0.01, 10_000), "units_per_month": (0, 100_000_000)}


def _num(v, name, lo, hi):
    """숫자(bool·NaN 제외)이고 [lo, hi] 안이면 v, 아니면 ValueError."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
        raise ValueError(f"{name}: 숫자여야 한다({v!r})")
    if not lo <= v <= hi:
        raise ValueError(f"{name}: {lo}~{hi} 범위여야 한다({v})")
    return v


def resolve_assumptions(user: dict | None = None) -> dict:
    """기본 가정에 사용자 입력을 덮어쓰고 검증한다. 모르는 키·범위 밖 값은 ValueError."""
    a = copy.deepcopy(DEFAULT_ASSUMPTIONS)
    for k, v in (user or {}).items():
        if k in ("wage_krw_per_hour", "automation_cost_krw_month"):
            a[k] = v
        elif k == "modules":
            for m, fields in (v or {}).items():
                if m not in a["modules"]:
                    raise ValueError(f"모르는 모듈: {m}")
                for f, x in fields.items():
                    if f not in ("minutes_per_unit", "units_per_month"):
                        raise ValueError(f"{m}: 바꿀 수 없는 항목 {f}")
                    a["modules"][m][f] = x
        else:
            raise ValueError(f"모르는 가정 항목: {k}")
    for k in ("wage_krw_per_hour", "automation_cost_krw_month"):
        _num(a[k], k, *LIMITS[k])
    for m, f in a["modules"].items():
        _num(f["minutes_per_unit"], f"{m}.minutes_per_unit", *LIMITS["minutes_per_unit"])
        if f["units_per_month"] is not None:
            _num(f["units_per_month"], f"{m}.units_per_month", *LIMITS["units_per_month"])
    return a


# ---- 계산(순수 함수: 실측값을 인자로 받는다) --------------------------------------------------------

def compute_effect(measured: dict, assumptions: dict | None = None) -> dict:
    """가정 + 실측 → 모듈별·합계 효과. envelope 반환(입력 위반이면 invalid)."""
    try:
        a = resolve_assumptions(assumptions)
    except ValueError as e:
        return invalid(str(e))
    wage = a["wage_krw_per_hour"]
    wl, secs = measured["workload"], measured["auto_seconds"]
    rows = []
    for m, f in a["modules"].items():
        given = f["units_per_month"] is not None
        units = f["units_per_month"] if given else wl[m]
        manual_min = units * f["minutes_per_unit"]
        auto, basis = secs[m], f"실측({wl[m]:g} {f['unit']} 기준)"
        if given and units != wl[m]:  # 다른 물량의 자동 시간은 잰 적이 없다: 실측 시간을 건수에 비례해 늘린 '추정'으로 표시한다
            if wl[m] <= 0:
                return invalid(f"{m}: 실측 물량이 0 이라 다른 물량({units:g})의 자동 처리 시간을 환산할 수 없다")
            auto = secs[m] * units / wl[m]
            basis = f"추정(실측 {wl[m]:g} {f['unit']} {secs[m]:.3g}초를 {units:g}에 비례 환산, 선형 가정)"
        saved_h = manual_min / 60 - auto / 3600
        rows.append({"module": m, "label": f["label"], "unit": f["unit"], "units": units,
                     "units_source": "입력" if given else "실측 건수", "minutes_per_unit": f["minutes_per_unit"],
                     "manual_minutes": manual_min, "auto_seconds": auto, "auto_seconds_measured": secs[m],
                     "auto_seconds_basis": basis, "saved_hours": saved_h, "saved_krw": saved_h * wage})
    gross = sum(r["saved_krw"] for r in rows)
    net = gross - a["automation_cost_krw_month"]
    saved_h = sum(r["saved_hours"] for r in rows)
    return ok({
        "disclaimer": DISCLAIMER,
        "assumptions": {"wage_krw_per_hour": wage, "automation_cost_krw_month": a["automation_cost_krw_month"],
                        "modules": a["modules"], "note": "모든 항목은 출처 없는 가정값이다. 화면에서 바꿀 수 있다."},
        "measured": measured,
        "modules": rows,
        "totals": {"manual_hours": sum(r["manual_minutes"] for r in rows) / 60,
                   "auto_hours": sum(r["auto_seconds"] for r in rows) / 3600,
                   "auto_time_has_estimate": any(r["auto_seconds"] != r["auto_seconds_measured"] for r in rows),
                   "saved_hours_month": saved_h, "gross_saving_krw_month": gross,
                   "automation_cost_krw_month": a["automation_cost_krw_month"], "net_saving_krw_month": net,
                   "saved_hours_year": saved_h * MONTHS_PER_YEAR, "net_saving_krw_year": net * MONTHS_PER_YEAR},
        "detection": measured["detection"],
        "delays_processed": measured["delays_processed"],
    })


# ---- 실측 ---------------------------------------------------------------------------------------

def _median_seconds(fn, repeats):
    xs = []
    for _ in range(repeats):
        t = time.perf_counter()
        fn()
        xs.append(time.perf_counter() - t)
    return statistics.median(xs)


def measure_automation(repeats: int = 3) -> dict:
    """임시 DB 에 가상 데이터를 심고 월마감 CLI(app.close.main)를 실제로 실행해 시간을 잰다. 실행마다 값이 달라진다.

    측정 방식: ①AX-1 = 월마감 CLI 1회(빈 거래 테이블에서 시작, 인입→검증→반영→집계→리포트 파일 쓰기 포함)의 벽시계 시간에서 정산 큐 생성 시간을 뺀 값.
              ②AX-2 = review_queue.build_queue(정산 대조 + 큐) repeats 회 중앙값.
              ③AX-3 = severity.process_center_delays(C센터 지연 전수 심각도·통지문) repeats 회 중앙값.
    AX-1 에는 정산 큐 생성 시간(close.main 이 timing["queue"] 로 알려 줌)을 뺀다: 그 단계는 ②AX-2 가 따로 재므로
    합계에 더하면 같은 일을 두 번 세게 된다(이중 계상). 세 모듈의 시간은 서로 겹치지 않는 단계다.
    ①은 한 번뿐인 콜드 실행(재실행하면 모두 '변화없음'이라 다른 일이 된다). ②③은 같은 DB 위 반복 실행의 중앙값.
    """
    if not isinstance(repeats, int) or isinstance(repeats, bool) or not 1 <= repeats <= 20:
        raise ValueError("repeats 는 1~20 정수")
    # close.main 은 DB 연결을 닫지 않는다(close.py 는 이 모듈 밖). Windows 는 열린 파일을 못 지우므로 gc 로 닫고, 그래도 안 되면 무시.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        tmp = Path(tmp)
        path = tmp / "effect.db"
        conn = db.connect(str(path))
        db.init_schema(conn)
        seed.seed(conn)
        csv_dir = seed.export_sample_csv(conn, tmp / "import")
        with conn:
            for t in ("billing_line", "monthly_ops", "orders"):  # 거래만 비워 CSV 인입을 처음부터 시킨다
                conn.execute(f"DELETE FROM {t}")
        conn.close()
        argv = ["--month", MONTH, "--db", str(path), "--in-dir", str(csv_dir), "--out-dir", str(tmp / "out")]
        stages = {}
        t0 = time.perf_counter()
        with redirect_stdout(io.StringIO()):
            code = close.main(argv, timing=stages)
        ax1 = max(0.0, time.perf_counter() - t0 - stages.get("queue", 0.0) / 1000)  # 큐 단계는 AX-2 몫
        if code != 0:
            raise RuntimeError(f"월마감 CLI 종료 코드 {code}")
        with open(tmp / "out" / "close_log.csv", newline="", encoding="utf-8") as f:
            log = list(csv.DictReader(f))[-1]
        conn = db.connect(str(path))
        try:
            queue = review_queue.build_queue(conn, MONTH)
            delays = severity.process_center_delays(conn, MONTH, CENTER)
            if queue["status"] != "ok" or delays["status"] != "ok":
                raise RuntimeError(f"측정 대상 계산 실패: {queue['reason']} / {delays['reason']}")
            ax2 = _median_seconds(lambda: review_queue.build_queue(conn, MONTH), repeats)
            ax3 = _median_seconds(lambda: severity.process_center_delays(conn, MONTH, CENTER), repeats)
        finally:
            conn.close()
            gc.collect()
    rows, s, dt = int(log["rows"]), queue["data"]["summary"], queue["data"]["detection"]
    return {
        "workload": {"ax1": rows / 1000, "ax2": s["total"], "ax3": delays["data"]["summary"]["delay_count"]},
        "auto_seconds": {"ax1": ax1, "ax2": ax2, "ax3": ax3},
        "detection": {"answer_key_applies": dt["answer_key_applies"], "planted": dt["planted"], "detected": dt["detected"], "rate": dt["rate"],
                      "false_positives": list(dt["false_positives"]), "queued": s["queued"], "total_lines": s["total"]},
        "delays_processed": delays["data"]["metrics"]["processed"],
        "csv_rows": rows, "quarantined_rows": int(log["quarantined"]),
        "method": {"ax1": "월마감 CLI(app.close.main) 1회 콜드 실행 벽시계 − 정산 큐 생성 시간(AX-2 와 겹쳐 제외)", "ax2": f"build_queue {repeats}회 중앙값",
                   "ax3": f"process_center_delays({CENTER}) {repeats}회 중앙값", "repeats": repeats,
                   "clock": "time.perf_counter", "data": "app.seed 가상 데이터(임시 SQLite 파일)"},
        "environment": {"python": platform.python_version(), "os": platform.platform(),
                        "machine": platform.machine(), "sqlite": sqlite3.sqlite_version},
    }


def run_effect(assumptions: dict | None = None, repeats: int = 3) -> dict:
    """측정 + 계산. 가정 검증을 먼저 해서 잘못된 입력이면 측정 없이 invalid 를 돌려준다."""
    try:
        resolve_assumptions(assumptions)
    except ValueError as e:
        return invalid(str(e))
    return compute_effect(measure_automation(repeats), assumptions)
