import os
from typing import Any

from dotenv import load_dotenv

from dart_client import (
    fetch_recent_disclosures,
    fetch_report_sections,
    find_business_report_rcept_no,
)
from db import get_cached_ai_summary, save_ai_summary

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"


def _get_gemini_api_key() -> str:
    load_dotenv(override=False)
    return (os.getenv("GEMINI_API_KEY") or "").strip()


def _build_disclosure_prompt(
    corp_name: str,
    corp_code: str,
    bsns_year: str,
    disclosures: list[dict[str, str]],
    report_sections: dict[str, str],
    is_bio: bool,
) -> str:
    """Gemini API에 전달할 1페이지 구조화 공시·주석 요약 프롬프트를 생성한다."""
    if disclosures:
        disc_lines = "\n".join(
            f"- [{d.get('rcept_dt', '-')}] {d.get('report_nm', '')} (접수번호: {d.get('rcept_no', '')})"
            for d in disclosures[:35]
        )
    else:
        disc_lines = "- 최근 1년 내 조회된 주요 공시가 없습니다."

    sec_blocks = []
    for sec_title, excerpt in report_sections.items():
        body = excerpt.strip() if excerpt and excerpt.strip() else "(해당 키워드 발췌 본문 없음)"
        sec_blocks.append(f"### [{sec_title}]\n{body}")
    sections_text = "\n\n".join(sec_blocks)

    bio_section_instruction = ""
    if is_bio:
        bio_section_instruction = """
5) **기술수출(L/O) 및 계약 구조 (`B-06~07`)**
   - 최근 기술이전·라이선스 계약 공시에서 반환 의무 없는 확정 선수금(Upfront)과 조건부 마일스톤(Milestone) 구분 여부
   - 임상 지연·중단·반환·품목허가 보완 등 파이프라인 리스크 공시 여부
"""

    prompt = f"""당신은 한국 상장사·비상장사 공시 및 감사보고서 주석 분석에 특화된 시니어 기업분석 애널리스트입니다.
아래 Open DART 공시 목록과 사업보고서 발췌 본문만을 근거로 **{corp_name} (고유번호: {corp_code}, 기준연도: {bsns_year}년)**에 대한 **1페이지 핵심 리포트**를 한국어 마크다운으로 작성해주세요.

[작성 원칙]
- 제공된 공시·본문에 없는 내용은 절대 추측하거나 지어내지 말고, 확인되지 않은 항목은 "공시·발췌 본문에서 특이사항 미확인"으로 명확히 표기하세요.
- 핵심 수치·날짜·계약 상대방·사채 조건 등 투자 의사결정에 직결되는 팩트를 간결한 불릿으로 정리하세요.
- 전체 분량은 한 화면에 읽기 좋은 1페이지 리포트 수준으로 압축하세요.

[필수 출력 구조]
1) **고객 집중도 & 경제적 해자 (`Q-01, Q-06`)**
   - 단일 매출처 비중 30~50% 초과 여부, 주요 고객 집중도 및 원재료 의존도
2) **R&D·개발비 회계 보수성 (`Q-07, B-01`)**
   - 연구개발비 비용화 vs 무형자산(개발비) 자산화 언급 및 손상차손 리스크
3) **우발부채·소송·감사의견 (`R-08~09`)**
   - 계류 소송, 지급보증, CB/BW 발행·전환가액 조정(리픽싱), 감사의견 및 핵심감사사항(KAM) 특이사항
4) **주주환원·지배구조 이슈 (`F-07~08`)**
   - 자기주식 취득·소각 여부, 유상증자·내부거래·물적분할/중복상장 등 지배구조 이슈{bio_section_instruction}

마지막에 반드시 아래 제목으로 **3줄 요약**을 작성하세요:
### 핵심 투자 체크포인트 & 주의할 꼬리위험(Tail Risk)
- (1줄) ...
- (2줄) ...
- (3줄) ...

---
## [입력 1] 최근 1년 주요 공시 목록
{disc_lines}

---
## [입력 2] 사업보고서/감사보고서 주요 주석 발췌
{sections_text}
"""
    return prompt


def analyze_disclosures(
    corp_code: str,
    corp_name: str = "",
    bsns_year: str = "2025",
    is_bio: bool = False,
    force_refresh: bool = False,
    model_name: str = DEFAULT_GEMINI_MODEL,
) -> dict[str, Any]:
    """
    Open DART 최근 1년 주요 공시 + 사업보고서 주석 발췌 본문을 Gemini API로 요약한다.
    - SQLite `ai_summaries` 테이블에 `(corp_code, bsns_year)` 기준으로 캐싱해 중복 호출 방지.
    - `.env`에 `GEMINI_API_KEY`가 없으면 예외 없이 안내 메시지를 반환한다.
    """
    norm_code = str(corp_code).strip().zfill(8)
    norm_year = str(bsns_year).strip()
    display_name = str(corp_name or norm_code).strip()

    # 1) SQLite 캐시 우선 조회
    if not force_refresh:
        cached = get_cached_ai_summary(norm_code, norm_year)
        if cached is not None and cached.get("summary"):
            return {
                "status": "ok",
                "corp_code": norm_code,
                "corp_name": cached.get("corp_name") or display_name,
                "bsns_year": norm_year,
                "model_name": cached.get("model_name") or model_name,
                "is_bio": cached.get("is_bio", is_bio),
                "summary": cached["summary"],
                "disclosures": cached.get("disclosures", []),
                "rcept_no": cached.get("rcept_no", ""),
                "updated_at": cached.get("updated_at", ""),
                "from_cache": True,
                "message": "로컬 SQLite 캐시에서 AI 공시 요약을 불러왔습니다.",
            }

    # 2) GEMINI_API_KEY 검증 (미설정 시 안전 안내 반환)
    api_key = _get_gemini_api_key()
    if not api_key:
        return {
            "status": "missing_api_key",
            "corp_code": norm_code,
            "corp_name": display_name,
            "bsns_year": norm_year,
            "model_name": model_name,
            "is_bio": is_bio,
            "summary": None,
            "disclosures": [],
            "rcept_no": "",
            "updated_at": "",
            "from_cache": False,
            "message": "GEMINI_API_KEY를 .env에 설정해주세요",
        }

    # 3) Open DART 최근 1년 주요 공시 + 사업보고서 주석 발췌 수집
    disclosures = fetch_recent_disclosures(norm_code, major_only=True, max_items=40)
    rcept_no = find_business_report_rcept_no(norm_code, norm_year, disclosures=disclosures)
    report_sections = fetch_report_sections(rcept_no) if rcept_no else {}

    if not disclosures and not any(report_sections.values()):
        return {
            "status": "no_data",
            "corp_code": norm_code,
            "corp_name": display_name,
            "bsns_year": norm_year,
            "model_name": model_name,
            "is_bio": is_bio,
            "summary": None,
            "disclosures": [],
            "rcept_no": rcept_no,
            "updated_at": "",
            "from_cache": False,
            "message": "최근 공시 또는 사업보고서 원문을 조회하지 못했습니다. DART_API_KEY와 사업연도를 확인해주세요.",
        }

    # 4) Gemini API 호출
    try:
        from google import genai
    except ImportError:
        return {
            "status": "missing_package",
            "corp_code": norm_code,
            "corp_name": display_name,
            "bsns_year": norm_year,
            "model_name": model_name,
            "is_bio": is_bio,
            "summary": None,
            "disclosures": disclosures,
            "rcept_no": rcept_no,
            "updated_at": "",
            "from_cache": False,
            "message": "google-genai 패키지가 설치되어 있지 않습니다. `pip install google-genai`로 설치해주세요.",
        }

    prompt = _build_disclosure_prompt(
        corp_name=display_name,
        corp_code=norm_code,
        bsns_year=norm_year,
        disclosures=disclosures,
        report_sections=report_sections,
        is_bio=is_bio,
    )

    try:
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=model_name,
            contents=prompt,
        )
        summary_md = (getattr(response, "text", None) or "").strip()
        if not summary_md:
            raise ValueError("Gemini API가 빈 응답을 반환했습니다.")
    except Exception as exc:
        return {
            "status": "error",
            "corp_code": norm_code,
            "corp_name": display_name,
            "bsns_year": norm_year,
            "model_name": model_name,
            "is_bio": is_bio,
            "summary": None,
            "disclosures": disclosures,
            "rcept_no": rcept_no,
            "updated_at": "",
            "from_cache": False,
            "message": f"AI 요약 생성 중 오류가 발생했습니다: {exc}",
        }

    # 5) SQLite ai_summaries 테이블에 저장
    save_ai_summary(
        corp_code=norm_code,
        bsns_year=norm_year,
        corp_name=display_name,
        model_name=model_name,
        is_bio=is_bio,
        summary_md=summary_md,
        disclosures=disclosures[:20],
        rcept_no=rcept_no,
    )

    cached_after = get_cached_ai_summary(norm_code, norm_year)
    return {
        "status": "ok",
        "corp_code": norm_code,
        "corp_name": display_name,
        "bsns_year": norm_year,
        "model_name": model_name,
        "is_bio": is_bio,
        "summary": summary_md,
        "disclosures": disclosures[:20],
        "rcept_no": rcept_no,
        "updated_at": cached_after["updated_at"] if cached_after else "",
        "from_cache": False,
        "message": "Gemini AI 공시·주석 요약을 생성하고 SQLite DB에 저장했습니다.",
    }
