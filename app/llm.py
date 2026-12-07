"""LLM 호출 단일 관문. 기본 꺼짐. 읽기/문장화에만 쓰고 판단·숫자·금액에는 쓰지 않는다.

프롬프트/응답은 로그에 남기지 않는다(횟수·지연·상태만).
"""
import datetime
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as _FutTimeout

log = logging.getLogger("llm")

TIMEOUT_S = 20.0  # 호출 1회 하드 타임아웃(초)


class LLMError(Exception): ...
class LLMDisabled(LLMError): ...
class LLMBlocked(LLMError): ...


class _Transient(Exception):
    """재시도 1회 허용 대상(네트워크/429/5xx)."""


_backend = None
_lock = threading.Lock()
_day = ""
_calls_today = 0
_blocked = 0
_sessions: dict[str, int] = {}


def set_backend(fn) -> None:
    """테스트 훅. fn(system, user, max_tokens, json_mode) -> str. None이면 해제."""
    global _backend
    _backend = fn


def reset_usage() -> None:
    global _day, _calls_today, _blocked
    with _lock:
        _day, _calls_today, _blocked = "", 0, 0
        _sessions.clear()


def _missing() -> list[str]:
    miss = [] if os.environ.get("LLM_ENABLED") == "1" else ["LLM_ENABLED=1"]
    miss += [v for v in ("OPENAI_API_KEY", "LLM_MODEL") if not os.environ.get(v)]
    return miss


def is_enabled() -> bool:
    return _backend is not None or not _missing()


def _limit(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def usage() -> dict:
    with _lock:
        _roll()
        return {"calls_today": _calls_today, "daily_limit": _limit("LLM_DAILY_CALL_LIMIT", 50),
                "session_limit": _limit("LLM_SESSION_CALL_LIMIT", 20), "blocked": _blocked}


def _roll() -> None:  # _lock 안에서만 호출
    global _day, _calls_today
    today = datetime.date.today().isoformat()
    if _day != today:
        _day, _calls_today = today, 0
        _sessions.clear()


def _reserve(session_id: str | None) -> None:
    """한도 검사 + 1회 차감. 네트워크 호출 전에 실행."""
    global _calls_today, _blocked
    with _lock:
        _roll()
        key = session_id or "_default"
        if (_calls_today >= _limit("LLM_DAILY_CALL_LIMIT", 50)
                or _sessions.get(key, 0) >= _limit("LLM_SESSION_CALL_LIMIT", 20)):
            _blocked += 1
            raise LLMError("호출 한도")
        _calls_today += 1
        _sessions[key] = _sessions.get(key, 0) + 1


def _openai_backend(system: str, user: str, max_tokens: int, json_mode: bool) -> str:
    import openai  # 지연 import: 꺼진 상태/CI에서는 SDK가 필요 없다
    try:
        client = openai.OpenAI(api_key=os.environ["OPENAI_API_KEY"], timeout=TIMEOUT_S, max_retries=0)
        kw = {"response_format": {"type": "json_object"}} if json_mode else {}
        # 먼저 '생각'에 토큰을 쓰는 모델은 작은 한도에서 빈 응답이 나온다(실측). 호출자의 max_tokens 는 하한으로만 쓴다.
        cap = max(max_tokens, _limit("LLM_MIN_COMPLETION_TOKENS", 1500))
        r = client.chat.completions.create(
            model=os.environ["LLM_MODEL"], max_completion_tokens=cap,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}], **kw)
        choice = r.choices[0]
        text = choice.message.content or ""
        if not text.strip():
            why = "길이 제한에 걸림" if choice.finish_reason == "length" else "내용 없음"
            raise LLMError(f"LLM 빈 응답({why}): LLM_MIN_COMPLETION_TOKENS 를 늘려 보세요")
        return text
    except (openai.APIConnectionError, openai.APITimeoutError,
            openai.RateLimitError, openai.InternalServerError) as e:
        raise _Transient(type(e).__name__) from None


def _call_with_timeout(fn, args) -> str:
    ex = ThreadPoolExecutor(max_workers=1)
    try:
        return ex.submit(fn, *args).result(timeout=TIMEOUT_S)
    except _FutTimeout:
        # shortcut: 스레드는 강제 종료 못 함(백그라운드로 끝까지 돎). SDK 자체 timeout이 이중 방어.
        raise _Transient("Timeout") from None
    finally:
        ex.shutdown(wait=False)


def complete(system: str, user: str, *, max_tokens: int = 400, json_mode: bool = False,
             session_id: str | None = None) -> str:
    global _blocked
    if not is_enabled():
        raise LLMDisabled("LLM 꺼짐: " + ", ".join(_missing()) + " 필요")
    from app import llm_guard
    try:
        llm_guard.check(system)
        llm_guard.check(user)
    except LLMBlocked:
        with _lock:
            _blocked += 1
        raise
    system, _ = llm_guard.mask(system)
    user, _ = llm_guard.mask(user)
    _reserve(session_id)
    fn = _backend or _openai_backend
    t0 = time.monotonic()
    status = "ok"
    try:
        for attempt in (1, 2):
            try:
                return _call_with_timeout(fn, (system, user, max_tokens, json_mode))
            except _Transient as e:
                status = f"transient:{e}"
                if attempt == 2:
                    raise LLMError(f"LLM 호출 실패(재시도 후): {e}") from None
                time.sleep(0.5)
    except LLMError:
        status = status if status != "ok" else "error"
        raise
    except Exception as e:  # SDK/네트워크 예외 메시지에 키가 섞일 수 있어 클래스명만 노출
        status = "error"
        raise LLMError(f"LLM 호출 실패: {type(e).__name__}") from None
    finally:
        log.info("llm status=%s ms=%d in_chars=%d", status,
                 (time.monotonic() - t0) * 1000, len(system) + len(user))
