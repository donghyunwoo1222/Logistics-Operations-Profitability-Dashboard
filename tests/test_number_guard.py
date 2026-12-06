"""숫자 가드(#30): 심어둔 위반 문장은 전부 차단하고, 정상 문장은 오탐 0 이어야 한다."""
from app import number_guard as g

ALLOWED = {482.0, 428.0, 54.0, 11.2, -10.0, 8.2, 96.3, 615, 420, 6305, 90.5, 97.0, "2026-11"}

# 일부러 숫자를 바꾸거나 근거 없는 숫자를 넣은 문장(전부 차단돼야 한다)
VIOLATIONS = [
    "매출은 483으로 전월 대비 +8.2%입니다.",            # 값 변조
    "영업이익은 54이며 이익률은 12.2%입니다.",           # 이익률 변조
    "영업이익은 전월 대비 +10.0%입니다.",               # 부호 뒤집기
    "정시 출고율은 69.3%로 목표 미달입니다.",            # 숫자 뒤바꿈
    "영남권 C 지연은 651건입니다.",                     # 자릿수 바꿈
    "운영비는 428이고 고객 D는 99건 문의했습니다.",      # 근거 없는 숫자 삽입
    "목표에 4,200건 부족합니다.",                       # 쉼표 포함 변조
    "매출은 482.5입니다.",                             # 소수 변조
    "2026-12 매출은 482입니다.",                        # 기간 변조
    "내년에는 15% 더 늘 전망입니다.",                    # 전망 숫자 환각
]
# 허용 수치만 쓴(표기 변형 포함) 정상 문장
NORMAL = [
    "매출은 482으로 전월 대비 +8.2%입니다.",
    "매출은 482.0, 운영비는 428.0입니다.",
    "정시 출고율은 96.3%로 목표(97.0%) 미달입니다.",
    "영업이익은 54입니다 (전월 대비 -10.0%).",
    "영업이익은 전월 대비 −10.0% 입니다.",              # 유니코드 마이너스
    "목표 정시 6,305건에 420건 부족, 지연은 615건입니다.",
    "목표 정시 6305건에 420건 부족합니다.",              # 쉼표 없는 표기
    "2026-11 영남권 C 정시율은 90.5%입니다.",
    "고객 D와 3PL 센터 C 운영 기록을 확인합니다.",       # 숫자 없음·식별자
    "센터 A-B 비교는 위 표를 보세요.",
]


def test_all_planted_violations_detected():
    missed = [s for s in VIOLATIONS if g.check(s, ALLOWED).ok]
    assert not missed, f"탐지 {len(VIOLATIONS) - len(missed)}/{len(VIOLATIONS)}, 놓침: {missed}"


def test_no_false_positive_on_normal_sentences():
    fp = [(s, g.check(s, ALLOWED).reason) for s in NORMAL if not g.check(s, ALLOWED).ok]
    assert not fp, f"오탐 {len(fp)}: {fp}"


def test_reason_names_the_offending_number():
    r = g.check("매출은 483입니다.", ALLOWED)
    assert not r.ok and [v.token for v in r.violations] == ["483"] and "483" in r.reason


def test_sign_is_distinct_and_variants_normalized():
    assert g.check("-10.0%", ALLOWED).ok and not g.check("10.0%", ALLOWED).ok
    assert [v for _, v in g.extract_numbers("1,234.50%와 482.0")] == [1234.5, 482.0]


def test_polish_default_is_identity_and_blocks_bad_polisher():
    s = "매출은 482입니다."
    assert g.polish(s, ALLOWED) == s
    assert g.polish(s, ALLOWED, lambda t: t + " 시장 점유율 33%.") == s  # 숫자를 끼워 넣은 문장은 버리고 원문 유지
    assert g.polish(s, ALLOWED, lambda t: t.replace("매출은", "매출액은")) == "매출액은 482입니다."
