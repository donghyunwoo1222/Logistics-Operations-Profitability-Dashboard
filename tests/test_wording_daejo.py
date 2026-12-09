"""'청구 N행' → '대조 N행' 통일: 월간 보고서·효과 화면·문서(보류 '청구없음' 행도 포함하므로 청구 행이라 부르지 않는다)."""
import re
from pathlib import Path

import pytest

from app import db, monthly_report, seed

ROOT = Path(__file__).resolve().parent.parent
BAD = re.compile(r"청구 ?(\d|\{)[^\n]*?행")


@pytest.fixture(scope="module")
def conn():
    c = db.connect()
    db.init_schema(c)
    seed.seed(c)
    return c


def test_monthly_report_uses_daejo(conn):
    md = monthly_report.build(conn, "2026-11")["markdown"]
    assert "대조 14행 중 일치 5행" in md and "청구 14행" not in md


@pytest.mark.parametrize("rel", ["app/ui_effect.py", "app/monthly_report.py", "docs/SUMMARY_A4.md", "docs/VERIFICATION.md"])
def test_no_cheonggu_rows_wording(rel):
    assert not BAD.search((ROOT / rel).read_text(encoding="utf-8")), rel
