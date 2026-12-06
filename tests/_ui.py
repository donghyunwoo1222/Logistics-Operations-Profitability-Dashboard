"""AppTest 보조: 멀티페이지 앱(streamlit_app.py + views/*.py)을 열어 원하는 페이지로 옮겨 준다.

from_file 은 진입 스크립트를 돌리고(기본 페이지 = 개요), switch_page 는 'views/<이름>.py' 로 옮긴다.
옮긴 뒤 run() 을 한 번 더 불러야 그 페이지 요소가 생긴다. session_state 는 첫 실행 전에 넣는다.
"""
from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parents[1] / "streamlit_app.py"
PAGES = ("overview", "analysis", "simulator", "delay", "global_ship", "settlement", "effect", "monthly")


def app_at(page: str = "overview", **state) -> AppTest:
    a = AppTest.from_file(str(APP), default_timeout=60)
    for k, v in state.items():
        a.session_state[k] = v
    a.run()
    if page != "overview":
        a.switch_page(f"views/{page}.py").run()
    assert not a.exception, [e.value for e in a.exception]
    return a


def goto(a: AppTest, page: str) -> AppTest:
    a.switch_page(f"views/{page}.py").run()
    assert not a.exception, [e.value for e in a.exception]
    return a


def md(a) -> str:
    return " ".join(m.value for m in a.markdown)
