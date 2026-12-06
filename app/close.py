"""월마감 CLI(이슈 #15): `python -m app.close --month 2026-11`
CSV 인입 → 품질 검증(격리 리포트) → DB 반영 → 월 집계·정산 큐 출력. 처리 시간을 실측해 출력하고 로그 CSV 에 남긴다(AX-5 입력).
입력 형식은 docs/IMPORT_FORMAT.md. 종료 코드: 0 완료(격리 행이 있어도), 2 치명 오류(파일·헤더·월 형식).
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from app import alloc, batch, calc, db, review_queue

M = 1_000_000


def _write_reports(out, res):
    month = res["month"]
    out.mkdir(parents=True, exist_ok=True)
    with open(out / f"quarantine_{month}.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["file", "row", "rule", "detail", "raw"])
        w.writerows([[b["file"], b["row"], b["rule"], b["detail"], b["raw"]] for b in res["quarantine"]])
    md = [f"# 월마감 품질 리포트 {month}", "", "| 파일 | 행 수 | 신규 | 갱신 | 변화없음 | 격리 |", "|---|---|---|---|---|---|"]
    md += [f"| {n}.csv | {f['rows']} | {f['inserted']} | {f.get('updated', 0)} | {f['unchanged']} | {f['quarantined']} |"
           for n, f in res["files"].items()]
    md += ["", "## 격리 사유", "", "| 규칙 | 설명 | 건수 |", "|---|---|---|"]
    md += [f"| {k} | {batch.RULES[k]} | {v} |" for k, v in sorted(res["rule_counts"].items())] or ["| (없음) | | 0 |"]
    md += ["", "## 격리 행(파일·행 번호)", ""] + [f"- {b['file']} {b['row']}행 `{b['rule']}`: {b['detail']}" for b in res["quarantine"]]
    md += ["", "## 처리 시간", ""] + [f"- {k}: {v} ms" for k, v in res["timing_ms"].items()]
    (out / f"quality_{month}.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    log = out / "close_log.csv"
    new = not log.exists()
    with open(log, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["ts", "month", "rows", "inserted", "unchanged", "quarantined", "total_ms"])
        fs = res["files"].values()
        w.writerow([datetime.now().isoformat(timespec="seconds"), month, sum(x["rows"] for x in fs),
                    sum(x["inserted"] + x.get("updated", 0) for x in fs), sum(x["unchanged"] for x in fs),
                    len(res["quarantine"]), res["timing_ms"]["total"]])


def _print(res, summary, queue, ledger):
    p = print
    p(f"== 월마감 {res['month']} ==")
    p("[1] 인입·품질 검증")
    for n, f in res["files"].items():
        p(f"  {n}.csv: {f['rows']:,}행 → 신규 {f['inserted']:,} / 갱신 {f.get('updated', 0)} / 변화없음 {f['unchanged']:,} / 격리 {f['quarantined']}")
    if not res["quarantine"]:
        p("  격리 행 없음")
    by = defaultdict(list)
    for b in res["quarantine"]:
        by[(b["rule"], b["file"])].append(b["row"])
    for (rule, file), rows in sorted(by.items()):
        shown = ",".join(map(str, rows[:10])) + (f" 외 {len(rows) - 10}건" if len(rows) > 10 else "")
        p(f"  ! {rule} ({batch.RULES[rule]}) {file} {len(rows)}건 — 행 {shown}")
    d = summary["data"] if summary["status"] == "ok" else None
    p("[2] 월 집계 (백만원)")
    if d:
        p(f"  매출 {d['revenue'] / M:,.0f} / 비용 {d['opex'] / M:,.0f} / 영업이익 {d['operating_profit'] / M:,.0f}"
          f" (인건비 {d['cost']['labor'] / M:,.1f}, 운송비 {d['cost']['transport'] / M:,.1f}, 기타 {d['cost']['other'] / M:,.1f})")
        p(f"  정시 출고 {d['on_time']['on_time']:,} / {d['on_time']['total']:,}")
    else:
        p(f"  집계 불가: {summary['reason']}")
    if res["quarantine"]:
        p(f"  ※ 격리 {len(res['quarantine'])}행은 반영되지 않았다. 원본 정정 후 재실행하기 전까지 위 집계는 불완전할 수 있다.")
    p("[3] 원장 대사(공통비 배부)")
    if ledger["status"] == "ok":
        a = ledger["data"]
        p(f"  원장 {a['ledger_total'] / M:,.1f} = 배부 {a['allocated_total'] / M:,.1f} + 미배부 {a['unallocated_total'] / M:,.1f} → 일치")
    else:
        p(f"  불일치/없음: {ledger['reason']}")
    p("[4] 정산 대조·검토 큐")
    if queue["status"] == "ok":
        s = queue["data"]["summary"]
        p(f"  전체 {s['total']}건 중 일치 {s['matched']} · 검토 큐 {s['queued']}건 (대기 {s['pending']}, 승인 {s['approved']},"
          f" 보류 {s['on_hold']}, 반려 {s['rejected']})")
        dt = queue["data"]["detection"]
        if dt["answer_key_applies"]:  # 정답표는 11월 가상 데이터용. 다른 데이터에는 탐지율을 내지 않는다
            p(f"  심어둔 오류 탐지 {dt['detected']}/{dt['planted']} (같은 종류 사유의 오탐 {len(dt['false_positives'])}건)")
        else:
            p("  심어둔 오류 정답표는 이 데이터에 해당하지 않아 탐지율을 내지 않는다")
        items = queue["data"]["items"]  # 차액 불일치는 판정(verdict)에서 직접 센다(큐 − 심은 오류 같은 뺄셈으로 추정하지 않는다)
        mism = sum(i["verdict"] == "mismatch" for i in items)
        p(f"  검토 큐 {s['queued']}건 = 계약 단가 대비 차액 불일치 {mism}건 + 보류 {sum(i['verdict'] == 'held' for i in items)}건")
    else:
        p(f"  대조 불가: {queue['reason']}")
    t = res["timing_ms"]
    p(f"[5] 처리 시간: 검증 {t['validate']:.0f} ms + 반영 {t['apply']:.0f} ms + 집계 {t['aggregate']:.0f} ms + 정산 큐 {t['queue']:.0f} ms = 총 {t['total']:.0f} ms")


def main(argv=None, timing=None):
    """timing 이 dict 면 단계별 ms(validate·apply·aggregate·queue·total)를 채워 준다(effect.py 가 겹치는 단계를 빼려고 쓴다)."""
    ap = argparse.ArgumentParser(prog="python -m app.close", description="월마감 배치")
    ap.add_argument("--month", required=True, help="YYYY-MM")
    ap.add_argument("--db", default="data/logistics.db")
    ap.add_argument("--in-dir", help="orders.csv·ops.csv·billing.csv 위치(기본 data/import/<month>)")
    ap.add_argument("--out-dir", default="data/close", help="품질 리포트·로그 위치")
    ap.add_argument("--actor", default="batch")
    a = ap.parse_args(argv)
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", a.month):
        print("오류: --month 는 YYYY-MM 형식", file=sys.stderr)
        return 2
    d = Path(a.in_dir or Path("data/import") / a.month)
    paths = {n: d / f"{n}.csv" for n in ("orders", "ops", "billing")}
    missing = [str(p) for p in paths.values() if not p.exists()]
    if missing:
        print("오류: 입력 파일 없음: " + ", ".join(missing) + "\n  (샘플은 `python -m app.seed` 가 data/import/2026-11 에 만든다)", file=sys.stderr)
        return 2
    t0 = time.perf_counter()
    conn = db.connect(a.db)
    db.init_schema(conn)
    try:
        res = batch.run_batch(conn, a.month, actor=a.actor, **{k: str(v) for k, v in paths.items()})
    except ValueError as e:
        print(f"오류: {e}", file=sys.stderr)
        return 2
    t1 = time.perf_counter()
    summary, ledger = calc.get_month_summary(conn, a.month), alloc.allocate_month(conn, a.month)
    t2 = time.perf_counter()
    queue = review_queue.build_queue(conn, a.month)
    t3 = time.perf_counter()
    res["timing_ms"].update(aggregate=round((t2 - t1) * 1000, 1), queue=round((t3 - t2) * 1000, 1),
                            total=round((t3 - t0) * 1000, 1))
    if timing is not None:
        timing.update(res["timing_ms"])
    _write_reports(Path(a.out_dir), res)
    _print(res, summary, queue, ledger)
    print(f"리포트: {Path(a.out_dir) / ('quality_' + a.month + '.md')}, {Path(a.out_dir) / ('quarantine_' + a.month + '.csv')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
