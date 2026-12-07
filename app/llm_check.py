"""수동 라이브 점검: python -m app.llm_check (본인 키로 1회만 호출). 키 없으면 호출 없이 종료."""
import os

from app import llm


def main() -> int:
    if not llm.is_enabled():
        print("LLM 꺼짐. 부족한 설정:", ", ".join(llm._missing()))
        print("호출하지 않았습니다.")
        return 0
    print("모델:", os.environ.get("LLM_MODEL", "(fake backend)"))
    try:
        ans = llm.complete("한 문장으로만 답하세요.",
                           "가상의 문장입니다: '샘플 화물이 오늘 가상 창고에 도착했다.' 이 문장을 쉬운 말로 다시 써 주세요.",
                           max_tokens=60)
    except llm.LLMError as e:
        print("실패:", e)
        return 1
    print("응답:", ans)
    print("사용량:", llm.usage())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
