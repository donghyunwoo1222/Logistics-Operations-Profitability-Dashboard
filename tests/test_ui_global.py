"""국제운송·견적·서류 점검 화면(app/ui_global.py): AppTest 로 기대 숫자, 거절 메시지, 확정값 불변을 본다."""
import hashlib

from streamlit.testing.v1 import AppTest


def _app():
    from app import db, seed, ui_global
    c = db.connect()
    db.init_schema(c)
    seed.seed(c)
    ui_global.render_global(c)


def run():
    a = AppTest.from_function(_app, default_timeout=60).run()
    assert not a.exception
    return a


def text(a):
    parts = [m.value for m in a.markdown] + [c.value for c in a.caption] + [e.value for e in a.error]
    for t in a.table:
        parts.append(t.value.to_string())
    for d in a.dataframe:
        parts.append(d.value.to_string())
    return " ".join(parts)


def ti(a, key):
    return next(w for w in a.text_input if w.key == key)


def ni(a, key):
    return next(w for w in a.number_input if w.key == key)


def test_default_values():
    t = text(run())
    for s in ("+150,000원", "3,000,000원", "3,150,000원", "1,200,000원", "1,562.5만원", "1,250만원", "312.5만원"):
        assert s in t
    assert "3일 지연" in t and "납기 11-24 초과 2일" in t
    assert "가상 시나리오이며 확정 정산 환율·마감 손익은 변경되지 않습니다" in t
    assert "실제 통관 판단이 아니라" in t


def test_fx_and_freight_are_separate_rows():
    a = run()
    rows = a.table[0].value
    assert any("환율 효과" in i for i in rows.index) and any("추가 운임" in i for i in rows.index)
    vals = dict(zip(rows.index, rows["금액"]))
    assert vals[next(i for i in vals if "환율 효과" in i)] == "+150,000원"
    assert vals[next(i for i in vals if "추가 운임" in i)] == "1,200,000원"


def test_fx_bad_input_blocked():
    for base in ("0", "-5"):  # 빈 값은 이제 확정 환율 사용
        a = run()
        ti(a, "gl_base").set_value(base).run()
        assert not a.exception and any("계산하지 않았습니다" in e.value for e in a.error)
        assert "+150,000원" not in text(a)
    a = run()
    ti(a, "gl_scen").set_value("abc").run()
    assert any("정수 숫자로 입력" in e.value for e in a.error)


def test_fx_scenario_changes_effect():
    a = run()
    ti(a, "gl_scen").set_value("1600").run()
    assert "+200,000원" in text(a)


def test_quote_out_of_range_rejected_and_boundary():
    for m in (-1, 100, 150):
        a = run()
        ni(a, "q_m").set_value(m).run()
        assert any("목표 이익률은 0% 이상 100% 미만" in e.value for e in a.error)
        assert "1,562.5만원" not in text(a)
    a = run()
    ni(a, "q_m").set_value(0).run()
    assert "1,250만원" in text(a) and not a.error


def test_doc_check_results():
    t = text(run())
    assert "✔ 통과" in t and "▲ 보류" in t and "5건" in t
    a = run()
    a.selectbox[0].set_value("정상 예제").run()
    assert "불일치·누락 없음" in text(a)


def _app_hash():
    import hashlib

    import streamlit as st

    from app import db, seed, ui_global
    c = db.connect()
    db.init_schema(c)
    seed.seed(c)
    h = lambda: hashlib.sha256("|".join(c.iterdump()).encode()).hexdigest()
    before = h()
    ui_global.render_global(c)
    st.session_state["same"] = h() == before


def test_confirmed_values_unchanged_by_scenario():
    """시나리오 환율을 바꿔 그려도 DB(확정 환율·마감 손익 포함) 해시가 같다."""
    a = AppTest.from_function(_app_hash, default_timeout=60).run()
    ti(a, "gl_scen").set_value("1700").run()
    assert not a.exception and a.session_state["same"] is True and "+400,000원" in text(a)
