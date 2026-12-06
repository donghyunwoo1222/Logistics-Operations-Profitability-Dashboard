"""AppTest 보조: 하단 '확장 화면' 탭 안의 요소를 빼고 본문 요소만 돌려준다(탭 내용은 문서 순서상 마지막)."""


def outside_tabs(a, kind):
    els = list(getattr(a, kind))
    inside = sum(len(getattr(t, kind)) for t in a.tabs)
    return els[: len(els) - inside] if inside else els
