"""AI 잠금 관문(app/ai_gate.py)과 화면 연결. 네트워크 없음: llm.set_backend 로 가짜 응답기를 꽂는다.

AI 켜짐 경로는 여기(AppTest)에서만 검증한다. 실제 키로 브라우저에서 누르지 않았다.
"""
import pytest

from app import ai_gate, doc_corpus, llm
from tests._ui import PAGES, app_at, goto

PW = "test-only-pw"  # 가짜 값. 실제 비밀번호가 아니다
NOTE = "AI는 글을 읽고 문장을 다듬는 데만 쓰입니다."
STATE = {"delay": {"delay_center": "C"}}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in ("LLM_ENABLED", "OPENAI_API_KEY", "LLM_MODEL", "APP_PASSWORD", "AI_MAX_FAILS_PER_HOUR"):
        monkeypatch.delenv(k, raising=False)
    llm.reset_usage()
    ai_gate.reset_global_fails()
    yield
    llm.set_backend(None)
    llm.reset_usage()
    ai_gate.reset_global_fails()


def _on(monkeypatch, fake, password=PW):
    llm.set_backend(fake)
    monkeypatch.setenv("LLM_MODEL", "fake-model")
    if password:
        monkeypatch.setenv("APP_PASSWORD", password)


def side(a) -> str:
    return " ".join(c.value for c in a.sidebar.caption)


def unlock(a, pw=PW):
    a.sidebar.text_input[0].set_value(pw)
    a.sidebar.button(key="_ai_unlock").click().run()
    return a


def btn(a, label):
    return next(b for b in a.button if b.label == label)


def _never(*_):
    raise AssertionError("AI 가 불리면 안 된다")


# --- 상태: off / locked / ready ---------------------------------------------------

def test_off_by_default_and_ai_button_disabled():
    a = app_at("global_ship")
    assert "상태: 꺼짐" in side(a) and not a.sidebar.text_input
    assert btn(a, "AI로 애매한 항목 읽기").disabled and not btn(a, "규칙으로만 읽기").disabled
    assert any("AI가 꺼져 있습니다" in c.value for c in a.caption)


def test_fail_closed_without_app_password(monkeypatch):
    _on(monkeypatch, _never, password=None)
    a = app_at("global_ship", _ai_unlocked=True)  # 세션 값을 꽂아도 비밀번호 설정 없이는 열리지 않는다
    assert "상태: 잠김" in side(a) and "APP_PASSWORD를 설정" in side(a)
    assert not a.sidebar.text_input  # 우회할 입력칸이 없다
    assert btn(a, "AI로 애매한 항목 읽기").disabled


def test_wrong_password_stays_locked_and_five_failures_stop_tries(monkeypatch):
    _on(monkeypatch, _never)
    a = app_at("overview")
    assert "상태: 잠김" in side(a)
    for i in range(1, ai_gate.MAX_TRIES):
        unlock(a, "wrong")
        assert "상태: 잠김" in side(a) and f"남은 시도 {ai_gate.MAX_TRIES - i}번" in side(a)
        assert a.sidebar.text_input[0].value == ""  # 틀린 값도 입력칸에 남기지 않는다
        assert not any("wrong" in str(v) for v in a.session_state.to_dict().values())
    unlock(a, "wrong")
    assert "5번 틀려" in side(a) and not a.sidebar.text_input
    assert "_ai_unlock" not in [b.key for b in a.sidebar.button]
    assert a.session_state["_ai_fails"] == ai_gate.MAX_TRIES
    a.run()
    assert "상태: 잠김" in side(a)


def test_correct_password_unlocks_and_shows_model(monkeypatch):
    _on(monkeypatch, _never)
    a = unlock(app_at("overview"))
    assert "상태: 사용 가능" in side(a) and "fake-model" in side(a) and "남은 호출" in side(a)
    assert not any(PW in str(v) for v in a.session_state.to_dict().values())  # 입력값을 남기지 않는다
    goto(a, "global_ship")
    assert not btn(a, "AI로 애매한 항목 읽기").disabled


# --- 프로세스 전체 틀린 시도 한도(새 세션을 열어도 피할 수 없다) -------------------------

class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_fresh_sessions_exhaust_global_limit(monkeypatch):
    _on(monkeypatch, _never)
    monkeypatch.setenv("AI_MAX_FAILS_PER_HOUR", "3")
    for i in range(1, 4):  # 세션마다 한 번씩만 틀려도 전체 한도는 쌓인다
        a = unlock(app_at("overview"), "wrong")
        assert ("남은 시도 4번" in side(a)) is (i < 3) and (ai_gate.TRY_LATER in side(a)) is (i == 3)
    fresh = app_at("overview")
    assert ai_gate.TRY_LATER in side(fresh) and not fresh.sidebar.text_input
    assert "상태: 잠김" in side(fresh)
    assert all(isinstance(t, float) for t in ai_gate._global_fails)  # 시각만 남고 입력값은 없다


def test_right_password_refused_while_globally_locked_out(monkeypatch):
    _on(monkeypatch, _never)
    monkeypatch.setenv("AI_MAX_FAILS_PER_HOUR", "2")
    waiting = app_at("overview")  # 입력칸이 이미 그려진 세션
    for _ in range(2):
        unlock(app_at("overview"), "wrong")
    unlock(waiting, PW)
    assert "상태: 잠김" in side(waiting) and ai_gate.TRY_LATER in side(waiting)
    assert "_ai_unlocked" not in waiting.session_state
    assert "_ai_fails" not in waiting.session_state  # 막힌 시도는 비교도, 세지도 않는다


def test_global_window_expires_with_injected_clock(monkeypatch):
    _on(monkeypatch, _never)
    monkeypatch.setenv("AI_MAX_FAILS_PER_HOUR", "1")
    clock = FakeClock()
    monkeypatch.setattr(ai_gate, "_clock", clock)
    unlock(app_at("overview"), "wrong")
    assert ai_gate.global_locked()
    clock.t += ai_gate.WINDOW_S - 1
    assert ai_gate.global_locked()  # 아직 1시간이 안 지남
    clock.t += 1
    assert not ai_gate.global_locked()
    a = unlock(app_at("overview"))
    assert "상태: 사용 가능" in side(a)


@pytest.mark.parametrize("page", PAGES)
def test_sidebar_panel_on_every_page(page):
    a = app_at(page, **STATE.get(page, {}))
    assert "AI 보조(선택)" in [m.value.strip("*") for m in a.sidebar.markdown]
    assert NOTE in side(a)


# --- 서류 텍스트 읽기 ---------------------------------------------------------------

def _table(a):
    return a.dataframe[-1].value


def test_rules_only_reading_with_ai_off():
    a = app_at("global_ship")
    btn(a, "규칙으로만 읽기").click().run()
    t = _table(a)
    assert set(t["방법"]) <= {"규칙", "없음"} and "규칙" in set(t["방법"])
    assert a.table[-1].value["판정"].iloc[0] == "▲ 보류"  # 정상 세트지만 규칙만으로는 포장명세 3항목을 못 읽어 보류
    assert any("AI는 읽기만 하고 통과·보류는 규칙이 판정합니다." in c.value for c in a.caption)


def test_ai_reading_with_fake_json(monkeypatch):
    _on(monkeypatch, doc_corpus.make_oracle(doc_corpus.build_corpus()))
    a = unlock(app_at("global_ship"))
    btn(a, "AI로 애매한 항목 읽기").click().run()
    assert not a.warning
    t = _table(a)
    assert "AI" in set(t["방법"]) and "없음" not in set(t["방법"])
    assert a.table[-1].value["판정"].iloc[0] == "✔ 통과"
    assert llm.usage()["calls_today"] == 1


def test_ai_failure_shows_message_and_rules_result(monkeypatch):
    def boom(*_):
        raise RuntimeError("network down")
    _on(monkeypatch, boom)
    a = unlock(app_at("global_ship"))
    btn(a, "AI로 애매한 항목 읽기").click().run()
    assert any("AI 읽기 실패" in w.value and "규칙으로 읽은 결과" in w.value for w in a.warning)
    assert "AI" not in set(_table(a)["방법"])
    assert a.table[-1].value["판정"].iloc[0] == "▲ 보류"


# --- 문장 다듬기 토글 ---------------------------------------------------------------

def test_wording_toggle_disabled_when_off_with_reason():
    a = app_at("monthly")
    assert a.toggle(key="monthly_ai").disabled
    assert any("AI 문장 다듬기 사용 불가" in c.value for c in a.caption)


def test_monthly_polish_accepted(monkeypatch):
    _on(monkeypatch, lambda s, u, *_: u.replace("규칙 기반으로 생성한 문서", "규칙에 따라 만든 문서"))
    a = unlock(app_at("monthly"))
    a.toggle(key="monthly_ai").set_value(True).run()
    assert any(c.value == "AI가 다듬음" for c in a.caption)
    assert any("숫자 가드 통과" in s.value for s in a.success)
    assert not a.get("download_button")[0].proto.disabled


def test_monthly_polish_that_changes_a_number_keeps_original(monkeypatch):
    _on(monkeypatch, lambda s, u, *_: u.replace("482", "999"))
    a = unlock(app_at("monthly"))
    a.toggle(key="monthly_ai").set_value(True).run()
    assert any(c.value == "원문 유지 (사유: 숫자 변경)" for c in a.caption)
    assert any("숫자 가드 통과" in s.value for s in a.success)  # 원문이므로 가드는 그대로 통과


def test_notice_polish_accepted_and_number_change_rejected(monkeypatch):
    _on(monkeypatch, lambda s, u, *_: u.replace("추가로 안내드리겠습니다", "추가로 알려 드리겠습니다"))
    a = unlock(app_at("delay", delay_center="C"))
    a.toggle(key="cause_2026-11_C_ai_notice").set_value(True).run()
    assert any(c.value == "AI가 다듬음" for c in a.caption)
    assert "알려 드리겠습니다" in a.code[-1].value and "안내드리겠습니다" in a.code[-2].value

    llm.set_backend(lambda s, u, *_: u.replace("분)", "1분)"))
    a.session_state["_ai_memo"] = {}
    a.run()
    assert any(c.value == "원문 유지 (사유: 숫자 변경)" for c in a.caption)
    assert a.code[-1].value == a.code[-2].value
