"""AI 보조 잠금 관문. 화면은 state() 가 'ready' 일 때만 AI 버튼을 켠다. 설명은 docs/AI_DESIGN.md 'UI와 비밀번호'.

- 'off': llm.is_enabled() 가 거짓(기본). 'locked': 켜졌지만 이 브라우저 세션에서 아직 안 풀림. 'ready': 풀림.
- 닫힌 쪽으로 실패(fail closed): AI 가 켜져 있어도 APP_PASSWORD 가 설정되지 않았으면 계속 'locked' 이다. 우회 없음.
- 비밀번호와 입력값은 저장·로그하지 않는다. session_state 에는 '풀렸다'는 참/거짓과 틀린 횟수만 남는다.
"""
from __future__ import annotations

import functools
import hmac
import os
import uuid

import streamlit as st

from app import llm, wording

MAX_TRIES = 5
NOTE = "AI는 글을 읽고 문장을 다듬는 데만 쓰입니다. 판정·숫자는 규칙이 합니다. 가상 데이터만 입력하세요."
LABEL = {"off": "꺼짐", "locked": "잠김", "ready": "사용 가능"}
REASON = {"off": "AI가 꺼져 있습니다(서버 설정).", "locked": "왼쪽 메뉴 'AI 보조(선택)'에서 비밀번호로 잠금을 풀어야 합니다."}
_OK, _FAILS, _SID = "_ai_unlocked", "_ai_fails", "_ai_sid"


def _password() -> str:
    """APP_PASSWORD: 환경변수 우선, 없으면 st.secrets. secrets 파일이 없거나 깨져도 빈 문자열(=잠김 유지)."""
    if os.environ.get("APP_PASSWORD"):
        return os.environ["APP_PASSWORD"]
    try:
        return str(st.secrets.get("APP_PASSWORD", "") or "")
    except Exception:  # noqa: BLE001 - 비밀값 저장소 문제로 앱이 죽으면 안 된다
        return ""


def state() -> str:
    try:  # secrets.toml 루트 값(OPENAI_API_KEY 등)을 os.environ 에 올려 llm.is_enabled() 가 보게 한다
        st.secrets.load_if_toml_exists()
    except Exception:  # noqa: BLE001
        pass
    if not llm.is_enabled():
        return "off"
    return "ready" if _password() and st.session_state.get(_OK) is True else "locked"


def unlock(entered: str) -> bool:
    """맞으면 True. 비밀번호 미설정·시도 초과면 항상 False. entered 는 어디에도 남기지 않는다."""
    s = st.session_state
    pw = _password()
    if not pw or s.get(_FAILS, 0) >= MAX_TRIES:
        return False
    if hmac.compare_digest(entered.encode(), pw.encode()):
        s[_OK] = True
        return True
    s[_FAILS] = s.get(_FAILS, 0) + 1
    return False


def session_id() -> str:
    return st.session_state.setdefault(_SID, uuid.uuid4().hex)


def complete_for_session():
    """doc_extract·wording 에 주입할 complete. 세션별 호출 한도가 이 세션 id 로 셈해진다."""
    return functools.partial(llm.complete, session_id=session_id())


def cached(complete):
    """성공한 응답만 이 세션에 기억해 같은 글을 다시 묻지 않는다(Streamlit 은 위젯을 만질 때마다 다시 실행된다)."""
    memo = st.session_state.setdefault("_ai_memo", {})

    def fn(system, user, **kw):
        k = (system, user, tuple(sorted(kw.items())))
        if k not in memo:
            memo[k] = complete(system, user, **kw)
        return memo[k]
    return fn


def wording_toggle(kind: str, key: str):
    """'AI로 문장 다듬기' 토글. ready 이고 켰을 때만 polisher, 아니면 None(원문 그대로)."""
    s = state()
    on = st.toggle("AI로 문장 다듬기", key=key, disabled=s != "ready")
    if s != "ready":
        st.caption(f"AI 문장 다듬기 사용 불가: {REASON[s]}")
        return None
    return wording.make_polisher(cached(complete_for_session()), kind=kind) if on else None


def wording_caption(report: dict) -> None:
    """polish_with_report 의 두 번째 값을 한 줄로. 거절 사유는 wording.REASONS 중 하나."""
    st.caption("AI가 다듬음" if report["used_ai"] else f"원문 유지 (사유: {report['reason'] or 'AI가 바꾼 곳 없음'})")


def _on_unlock(key: str) -> None:
    # 입력칸 키를 시도마다 바꿔(_ai_pw_<횟수>) 화면 입력칸도 비운다. 같은 키에 ""를 넣으면 브라우저에 값이 남았다(실측)
    st.session_state["_ai_msg"] = "ok" if unlock(st.session_state.pop(key, "") or "") else "bad"


def sidebar_panel() -> None:
    s = state()
    with st.sidebar:
        st.markdown("**AI 보조(선택)**")
        st.caption(f"상태: {LABEL[s]}" + (f" · 모델 {os.environ.get('LLM_MODEL', '')}" if s == "ready" else ""))
        if s == "locked":
            fails = st.session_state.get(_FAILS, 0)
            if not _password():
                st.caption("AI를 쓰려면 운영자가 APP_PASSWORD를 설정해야 합니다. 그 전까지는 잠겨 있습니다.")
            elif fails >= MAX_TRIES:
                st.caption(f"비밀번호를 {MAX_TRIES}번 틀려 이 세션에서는 더 시도할 수 없습니다.")
            else:
                key = f"_ai_pw_{fails}"
                st.text_input("AI 비밀번호", type="password", key=key)
                st.button("잠금 해제", on_click=_on_unlock, args=(key,), key="_ai_unlock", width="stretch")
                if st.session_state.pop("_ai_msg", None) == "bad":
                    st.caption(f"비밀번호가 맞지 않습니다. 남은 시도 {MAX_TRIES - fails}번.")
        elif s == "ready":
            st.session_state.pop("_ai_msg", None)
            u = llm.usage()
            st.caption(f"오늘 남은 호출 {max(0, u['daily_limit'] - u['calls_today'])}/{u['daily_limit']}회")
        st.caption(NOTE)
