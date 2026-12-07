import threading
import time

import pytest

from app import llm
from app.llm import LLMBlocked, LLMDisabled, LLMError


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for v in ("LLM_ENABLED", "OPENAI_API_KEY", "LLM_MODEL", "LLM_DAILY_CALL_LIMIT",
              "LLM_SESSION_CALL_LIMIT", "LLM_BLOCKLIST"):
        monkeypatch.delenv(v, raising=False)
    llm.set_backend(None)
    llm.reset_usage()
    yield
    llm.set_backend(None)
    llm.reset_usage()


def test_disabled_by_default():
    assert not llm.is_enabled()
    with pytest.raises(LLMDisabled) as e:
        llm.complete("s", "u")
    assert "LLM_ENABLED" in str(e.value)


def test_enabled_needs_all_three(monkeypatch):
    monkeypatch.setenv("LLM_ENABLED", "1")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    assert not llm.is_enabled()  # 모델 없음 → 꺼짐(기본 모델 없음)
    monkeypatch.setenv("LLM_MODEL", "m")
    assert llm.is_enabled()
    monkeypatch.setenv("LLM_ENABLED", "0")
    assert not llm.is_enabled()


def test_fake_backend_enables_and_passthrough():
    seen = []
    llm.set_backend(lambda s, u, mt, jm: seen.append((s, u, mt, jm)) or "OK")
    assert llm.is_enabled()
    assert llm.complete("sys", "usr", max_tokens=7, json_mode=True) == "OK"
    assert seen == [("sys", "usr", 7, True)]
    assert llm.usage()["calls_today"] == 1


def test_masks_both_texts_before_sending():
    seen = []
    llm.set_backend(lambda s, u, mt, jm: seen.append((s, u)) or "OK")
    llm.complete("문의 a@b.com", "전화 010-1234-5678")
    assert seen == [("문의 [EMAIL]", "전화 [PHONE]")]


def test_blocked_text_never_reaches_backend(monkeypatch):
    monkeypatch.setenv("LLM_BLOCKLIST", "비밀회사")
    called = []
    llm.set_backend(lambda *a: called.append(1) or "OK")
    with pytest.raises(LLMBlocked):
        llm.complete("비밀회사 시스템", "u")
    with pytest.raises(LLMBlocked):
        llm.complete("s", "주민 900101-1234567")
    assert not called
    u = llm.usage()
    assert u["blocked"] == 2 and u["calls_today"] == 0  # 차단은 예산을 쓰지 않음


def test_budget_blocks_before_backend(monkeypatch):
    monkeypatch.setenv("LLM_DAILY_CALL_LIMIT", "2")
    called = []
    llm.set_backend(lambda *a: called.append(1) or "OK")
    llm.complete("s", "u"); llm.complete("s", "u")
    with pytest.raises(LLMError, match="호출 한도"):
        llm.complete("s", "u")
    assert len(called) == 2
    assert llm.usage() == {"calls_today": 2, "daily_limit": 2, "session_limit": 20, "blocked": 1}


def test_session_limit_is_per_session(monkeypatch):
    monkeypatch.setenv("LLM_SESSION_CALL_LIMIT", "1")
    llm.set_backend(lambda *a: "OK")
    llm.complete("s", "u", session_id="a")
    with pytest.raises(LLMError, match="호출 한도"):
        llm.complete("s", "u", session_id="a")
    llm.complete("s", "u", session_id="b")


def test_bad_limit_env_falls_back(monkeypatch):
    monkeypatch.setenv("LLM_DAILY_CALL_LIMIT", "abc")
    assert llm.usage()["daily_limit"] == 50


def test_errors_wrapped_without_leaking_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-FAKESECRET123")

    def boom(*a):
        raise RuntimeError("auth failed for sk-FAKESECRET123")
    llm.set_backend(boom)
    with pytest.raises(LLMError) as e:
        llm.complete("s", "u")
    assert "FAKESECRET" not in str(e.value)
    assert e.value.__cause__ is None and e.value.__suppress_context__


def test_transient_retried_once(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    n = []

    def flaky(*a):
        n.append(1)
        if len(n) == 1:
            raise llm._Transient("RateLimitError")
        return "OK"
    llm.set_backend(flaky)
    assert llm.complete("s", "u") == "OK" and len(n) == 2

    n.clear()
    llm.set_backend(lambda *a: n.append(1) or (_ for _ in ()).throw(llm._Transient("X")))
    with pytest.raises(LLMError):
        llm.complete("s", "u")
    assert len(n) == 2  # 최대 1회 재시도, 폭주 없음


def test_timeout_with_slow_fake(monkeypatch):
    monkeypatch.setattr(llm, "TIMEOUT_S", 0.05)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    n = []

    def slow(*a):
        n.append(1)
        threading.Event().wait(0.3)
        return "late"
    llm.set_backend(slow)
    t0 = time.monotonic()
    with pytest.raises(LLMError):
        llm.complete("s", "u")
    assert time.monotonic() - t0 < 0.25 and len(n) == 2


def test_llm_check_without_key_makes_no_call(capsys):
    from app import llm_check
    assert llm_check.main() == 0
    out = capsys.readouterr().out
    assert "LLM_ENABLED=1" in out and "OPENAI_API_KEY" in out and "LLM_MODEL" in out


# --- 빈 응답·토큰 하한(실측: 작은 한도에서 모델이 빈 문자열을 돌려줌) ---
def _fake_openai(monkeypatch, content, finish="stop"):
    import sys
    import types

    seen = {}

    class _Err(Exception):
        pass

    def create(**kw):
        seen.update(kw)
        msg = types.SimpleNamespace(content=content)
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg, finish_reason=finish)])

    mod = types.SimpleNamespace(
        OpenAI=lambda **kw: types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create))),
        APIConnectionError=_Err, APITimeoutError=_Err, RateLimitError=_Err, InternalServerError=_Err)
    monkeypatch.setitem(sys.modules, "openai", mod)
    monkeypatch.setenv("LLM_ENABLED", "1")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")
    return seen


def test_small_max_tokens_is_raised_to_floor(monkeypatch):
    seen = _fake_openai(monkeypatch, "안녕하세요")
    assert llm.complete("s", "u", max_tokens=60) == "안녕하세요"
    assert seen["max_completion_tokens"] == 1500
    llm.complete("s", "u", max_tokens=4000)
    assert seen["max_completion_tokens"] == 4000


def test_floor_can_be_changed_by_env(monkeypatch):
    seen = _fake_openai(monkeypatch, "ok")
    monkeypatch.setenv("LLM_MIN_COMPLETION_TOKENS", "0")
    llm.complete("s", "u", max_tokens=60)
    assert seen["max_completion_tokens"] == 60


@pytest.mark.parametrize("finish,hint", [("length", "길이 제한"), ("stop", "내용 없음")])
def test_empty_response_is_an_error(monkeypatch, finish, hint):
    _fake_openai(monkeypatch, "", finish)
    with pytest.raises(LLMError) as e:
        llm.complete("s", "u")
    assert hint in str(e.value)
