import html
import io
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timedelta
from typing import Any

import pandas as pd
import requests
from dotenv import load_dotenv

from db import (
    get_all_cached_company_ksic,
    get_cached_company_info,
    get_cached_financials,
    get_cached_valid_financial_corp_codes,
    init_db,
    save_company_info_cache,
    save_financials_cache,
)

load_dotenv()
DART_API_KEY = os.getenv("DART_API_KEY")
BASE_URL = "https://opendart.fss.or.kr/api"
DATA_DIR = "data"
CORP_MAP_PATH = os.path.join(DATA_DIR, "corp_map.csv")
CORP_MAP_ALL_PATH = os.path.join(DATA_DIR, "corp_map_all.csv")

DEFAULT_SECTOR = "기타"
DEFAULT_MARKET = "기타"
UNCLASSIFIED_KSIC = "미분류(조회 시 갱신)"

# GICS 11개 섹터 표준 목록
GICS_SECTORS = [
    "에너지 (Energy)",
    "소재 (Materials)",
    "산업재 (Industrials)",
    "경기소비재 (Consumer Discretionary)",
    "필수소비재 (Consumer Staples)",
    "헬스케어 (Health Care)",
    "금융 (Financials)",
    "정보기술 (Information Technology)",
    "커뮤니케이션 서비스 (Communication Services)",
    "유틸리티 (Utilities)",
    "부동산 (Real Estate)",
]

# 한국표준산업분류(KSIC) 21개 대분류 표준 목록
KSIC_MAJOR_CATEGORIES = [
    "A. 농업, 임업 및 어업",
    "B. 광업",
    "C. 제조업",
    "D. 전기, 가스, 증기 및 공기 조절 공급업",
    "E. 수도, 하수 및 폐기물 처리, 원료 재생업",
    "F. 건설업",
    "G. 도매 및 소매업",
    "H. 운수 및 창고업",
    "I. 숙박 및 음식점업",
    "J. 정보통신업",
    "K. 금융 및 보험업",
    "L. 부동산업",
    "M. 전문, 과학 및 기술 서비스업",
    "N. 사업시설 관리, 사업 지원 및 임대 서비스업",
    "O. 공공 행정, 국방 및 사회보장 행정",
    "P. 교육 서비스업",
    "Q. 보건업 및 사회복지 서비스업",
    "R. 예술, 스포츠 및 여가관련 서비스업",
    "S. 협회 및 단체, 수리 및 기타 개인 서비스업",
    "T. 가구 내 고용활동 및 달리 분류되지 않은 자가 소비 생산활동",
    "U. 국제 및 외국기관",
]

# KSIC 2자리 코드 구간 -> 21개 대분류 매핑 (한국표준산업분류 10/11차 기준)
_KSIC_RANGES: list[tuple[int, int, str]] = [
    (1, 3, "A. 농업, 임업 및 어업"),
    (5, 8, "B. 광업"),
    (10, 34, "C. 제조업"),
    (35, 35, "D. 전기, 가스, 증기 및 공기 조절 공급업"),
    (36, 39, "E. 수도, 하수 및 폐기물 처리, 원료 재생업"),
    (41, 42, "F. 건설업"),
    (45, 47, "G. 도매 및 소매업"),
    (49, 52, "H. 운수 및 창고업"),
    (55, 56, "I. 숙박 및 음식점업"),
    (58, 63, "J. 정보통신업"),
    (64, 66, "K. 금융 및 보험업"),
    (68, 68, "L. 부동산업"),
    (70, 73, "M. 전문, 과학 및 기술 서비스업"),
    (74, 76, "N. 사업시설 관리, 사업 지원 및 임대 서비스업"),
    (84, 84, "O. 공공 행정, 국방 및 사회보장 행정"),
    (85, 85, "P. 교육 서비스업"),
    (86, 87, "Q. 보건업 및 사회복지 서비스업"),
    (90, 91, "R. 예술, 스포츠 및 여가관련 서비스업"),
    (94, 96, "S. 협회 및 단체, 수리 및 기타 개인 서비스업"),
    (97, 98, "T. 가구 내 고용활동 및 달리 분류되지 않은 자가 소비 생산활동"),
    (99, 99, "U. 국제 및 외국기관"),
]

_KSIC_LETTER_MAP: dict[str, str] = {
    cat.split(".")[0].strip().upper(): cat for cat in KSIC_MAJOR_CATEGORIES
}

# 대표 대형 외감·사업보고서 제출 비상장사 목록 (corp_code -> 예상 KSIC 대분류)
# 실제 분류는 Open DART company.json(induty_code) 조회 결과로 최종 검증하며,
# 탭 2 KSIC 탐색 시 SPC/비외감 법인보다 우선 후보로 탐색해 0건 문제를 방지한다.
REPRESENTATIVE_UNLISTED_BY_KSIC: dict[str, list[str]] = {
    "C. 제조업": [
        "00912006",  # 삼성디스플레이
        "00907679",  # 삼성바이오에피스 (제약·바이오 21)
        "01592447",  # 에스케이온
        "00138020",  # SK실트론
        "01620971",  # 포스코
        "00105174",  # 에이치디현대오일뱅크
        "00165459",  # GS칼텍스
        "00852078",  # 에스케이지오센트릭
        "00461593",  # 한화토탈에너지스
        "00332468",  # 에이치디현대삼호
        "00120988",  # 삼성메디슨
        "00221524",  # 보령바이오파마 (제약·바이오 21)
        "01079210",  # 에스케이플라즈마 (제약·바이오 21)
        "00969396",  # 동아제약 (제약·바이오 21)
        "01093140",  # 에스케이바이오텍 (제약·바이오 21)
    ],
    "D. 전기, 가스, 증기 및 공기 조절 공급업": [
        "00382001",  # 한국수력원자력
        "00383019",  # 한국서부발전
        "00382834",  # 한국남부발전
        "00393636",  # 한국동서발전
        "00396518",  # 한국중부발전
        "00389013",  # 한국남동발전
        "00646495",  # 한화에너지
        "00267058",  # 에스케이이엔에스
    ],
    "F. 건설업": [
        "00349927",  # 현대엔지니어링
        "00100814",  # 포스코이앤씨
        "00120438",  # 롯데건설
        "00131799",  # 에스케이에코플랜트
        "00236614",  # 호반건설
    ],
    "G. 도매 및 소매업": [
        "01423068",  # 씨제이올리브영
        "01137727",  # 무신사
        "01019166",  # 쿠팡
        "01153956",  # 컬리
        "00186513",  # 코리아세븐
        "01003031",  # 이마트24
        "00300061",  # 홈플러스
        "00259572",  # 코스트코코리아
        "01187476",  # 오아시스
    ],
    "H. 운수 및 창고업": [
        "00207676",  # 롯데글로벌로지스
        "00306782",  # 인천국제공항공사
        "00311252",  # 한국도로공사
        "01008063",  # 케이지지엔에스
    ],
    "I. 숙박 및 음식점업": [
        "01275948",  # 투썸플레이스
        "00359386",  # 에스씨케이컴퍼니
        "00948685",  # 비케이알
        "01995325",  # 파리크라상
    ],
    "J. 정보통신업": [
        "01212921",  # 비바리퍼블리카
        "01310241",  # 두나무
        "01214044",  # 빗썸
        "00299367",  # 에스엘엘중앙
        "01015805",  # 카카오엔터테인먼트
        "01250666",  # 카카오모빌리티
        "00777272",  # 네이버클라우드
        "01063273",  # 우아한형제들
        "00907864",  # 야놀자
        "01134766",  # 직방
        "01083587",  # 리디
        "01547845",  # 당근마켓
        "01541443",  # 미소정보기술
    ],
    "K. 금융 및 보험업": [
        "00112882",  # 교보생명보험
        "00222374",  # 현대카드
        "00219051",  # 롯데카드
        "00426998",  # 신한카드
        "01529195",  # 토스뱅크
        "00104476",  # 국민은행
        "00137571",  # 신한은행
        "00156017",  # 하나은행
        "00908021",  # 농협금융지주
    ],
    "L. 부동산업": [
        "00783787",  # 한국토지주택공사
    ],
    "M. 전문, 과학 및 기술 서비스업": [
        "00217798",  # 삼성글로벌리서치
        "01979026",  # 에피스넥스랩
        "01822481",  # 하나이엔씨
        "02060343",  # 이뮨앱스
        "02071349",  # 인애이블퓨전
    ],
}

REPRESENTATIVE_UNLISTED_CODES: list[str] = [
    code for codes in REPRESENTATIVE_UNLISTED_BY_KSIC.values() for code in codes
]

# 일반 사업보고서(XBRL) 미제출 비율이 매우 높은 특수목적법인(SPC)·유동화·조합 키워드
_SPC_SHELL_KEYWORDS: tuple[str, ...] = (
    "제일차",
    "제이차",
    "제삼차",
    "제사차",
    "제오차",
    "제육차",
    "제칠차",
    "제팔차",
    "제구차",
    "제십차",
    "유동화전문",
    "사모투자",
    "투자조합",
    "위탁관리부동산투자",
    "부동산투자회사",
    "기업인수목적",
    "행복기숙사",
    "피에프브이",
    "PFV",
    "프로젝트금융투자",
    "재단법인",
    "사단법인",
    "학교법인",
    "의료법인",
)


def is_likely_spc_or_shell(corp_name: Any) -> bool:
    """유동화전문회사(SPC)·사모투자·조합 등 일반 영업 재무제표가 드문 특수목적법인 여부를 판별한다."""
    text = _normalize_text(corp_name).upper()
    if not text:
        return True
    if any(kw.upper() in text for kw in _SPC_SHELL_KEYWORDS):
        return True
    # "○○제1차", "○○제23차" 패턴
    if re.search(r"제\d+차", text):
        return True
    return False

# KRX 업종/산업명 -> GICS 11개 섹터 키워드 매핑 (우선순위 순)
_GICS_KEYWORD_RULES: list[tuple[str, tuple[str, ...]]] = [
    (
        "유틸리티 (Utilities)",
        ("전기업", "배관공급", "증기, 냉·온수", "공기조절 공급", "수도업", "상수도", "가스 공급"),
    ),
    (
        "에너지 (Energy)",
        ("석유 정제", "석유정제", "연료 소매", "원유", "천연가스", "석탄", "에너지"),
    ),
    (
        "부동산 (Real Estate)",
        ("부동산", "리츠"),
    ),
    (
        "금융 (Financials)",
        ("금융", "은행", "저축기관", "보험", "신탁", "집합투자", "증권", "여신", "투자"),
    ),
    (
        "헬스케어 (Health Care)",
        ("의약", "의료용", "바이오", "제약", "병원", "보건", "자연과학 및 공학 연구개발"),
    ),
    (
        "정보기술 (Information Technology)",
        (
            "통신 및 방송 장비",
            "반도체",
            "소프트웨어",
            "컴퓨터",
            "전자부품",
            "영상 및 음향기기",
            "측정, 시험, 항해",
            "정밀기기",
            "사진장비",
            "광학기기",
            "정보 서비스업",
            "시스템 통합",
            "마그네틱",
            "기록매체",
        ),
    ),
    (
        "커뮤니케이션 서비스 (Communication Services)",
        (
            "전기 통신",
            "텔레비전 방송",
            "방송프로그램",
            "영화",
            "비디오물",
            "오디오물",
            "영상·오디오물",
            "광고업",
            "포털",
            "인터넷 정보매개",
            "출판업",
            "창작 및 예술",
            "게임",
            "엔터테인먼트",
        ),
    ),
    (
        "필수소비재 (Consumer Staples)",
        (
            "식품",
            "음료",
            "음·식료품",
            "담배",
            "도축",
            "육류",
            "수산물",
            "과실",
            "채소",
            "곡물",
            "낙농",
            "유지",
            "사료",
            "떡, 빵",
            "과자류",
            "도시락",
            "어로 어업",
            "작물 재배",
            "농·축산물",
            "종합 소매업",
            "생활용품",
        ),
    ),
    (
        "경기소비재 (Consumer Discretionary)",
        (
            "자동차",
            "의복",
            "섬유",
            "직물",
            "방적",
            "가죽",
            "가방",
            "신발",
            "가구",
            "가정용 기기",
            "가전제품",
            "숙박",
            "여행사",
            "유원지",
            "오락",
            "스포츠",
            "운동 및 경기용구",
            "악기",
            "귀금속",
            "장신용품",
            "교습 학원",
            "교육",
            "무점포 소매업",
            "상품 전문 소매업",
            "개인 및 가정용품",
            "개인 서비스업",
        ),
    ),
    (
        "소재 (Materials)",
        (
            "철강",
            "비철금속",
            "금속 주조",
            "화학",
            "플라스틱",
            "고무",
            "시멘트",
            "석회",
            "요업",
            "유리",
            "비금속 광물",
            "펄프",
            "종이",
            "판지",
            "골판지",
            "목재",
            "나무제품",
            "비료",
            "농약",
            "광업",
        ),
    ),
    (
        "산업재 (Industrials)",
        (
            "기계",
            "건설",
            "공사",
            "전동기",
            "발전기",
            "전기장비",
            "일차전지",
            "이차전지",
            "절연선",
            "케이블",
            "전구 및 조명",
            "금속 가공",
            "구조용 금속",
            "선박",
            "항공기",
            "우주선",
            "무기",
            "운송",
            "운수",
            "화물",
            "창고",
            "임대업",
            "엔지니어링",
            "건축기술",
            "사업지원",
            "사업시설",
            "경비",
            "경영 컨설팅",
            "회사 본부",
            "폐기물",
            "원료 재생",
            "도매업",
            "중개업",
            "인쇄",
            "전문디자인",
            "과학기술 서비스",
            "전문, 과학 및 기술",
            "전문 서비스",
            "시장조사",
            "기타 제품 제조",
        ),
    ),
]


def _normalize_text(val: Any) -> str:
    if val is None or pd.isna(val):
        return ""
    text = str(val).strip()
    if text.lower() in ("", "nan", "none", "-"):
        return ""
    return text


_CORP_PREFIX_PATTERN = re.compile(
    r"(?:\(\s*주\s*\)|㈜|주식회사|\(\s*유\s*\)|유한회사|\(\s*합\s*\)|합자회사|합명회사|\(\s*사\s*\)|사단법인|\(\s*재\s*\)|재단법인)"
)
_CORP_SPACE_PUNCT_PATTERN = re.compile(r"[\s·ㆍ・\-_,./()（）]+")


def normalize_corp_name(name: Any) -> str:
    """
    기업명 검색용 정규화 함수.
    '(주)', '㈜', '주식회사', '(유)', '유한회사', 공백 및 구분 기호를 제거하고 소문자로 통일한다.
    """
    text = _normalize_text(name)
    if not text:
        return ""
    cleaned = _CORP_PREFIX_PATTERN.sub("", text)
    cleaned = _CORP_SPACE_PUNCT_PATTERN.sub("", cleaned)
    return cleaned.lower()


def search_corps_by_query(
    df: pd.DataFrame,
    query: str,
    limit: int | None = None,
) -> pd.DataFrame:
    """
    기업 목록 DataFrame에서 기업명('(주)'·'주식회사'·공백 제거 부분 일치),
    종목코드(6자리), 고유번호(8자리)로 검색해 정확도·상장여부·최근공시일 순으로 정렬해 반환한다.
    """
    if df.empty:
        return df.copy()

    raw_q = _normalize_text(query)
    if not raw_q:
        return df.iloc[0:0].copy()

    norm_q = normalize_corp_name(raw_q)
    raw_q_lower = raw_q.lower()
    digits_q = "".join(ch for ch in raw_q if ch.isdigit())
    code6_q = digits_q.zfill(6) if (digits_q and len(digits_q) <= 6) else ""
    code8_q = digits_q.zfill(8) if (digits_q and len(digits_q) <= 8) else ""

    corp_names = df["corp_name"].fillna("").astype(str)
    norm_names = corp_names.map(normalize_corp_name)

    name_match = corp_names.str.lower().str.contains(raw_q_lower, regex=False, na=False)
    if norm_q:
        name_match = name_match | norm_names.str.contains(norm_q, regex=False, na=False)

    exact_match = corp_names.str.lower() == raw_q_lower
    if norm_q:
        exact_match = exact_match | (norm_names == norm_q)

    mask = name_match
    if "stock_code" in df.columns:
        stock_codes = df["stock_code"].fillna("").astype(str).str.strip()
        stock_match = (stock_codes == raw_q) | ((stock_codes != "") & (stock_codes == code6_q) if code6_q else False)
        mask = mask | stock_match
        exact_match = exact_match | stock_match
        is_listed = stock_codes != ""
    else:
        is_listed = pd.Series(False, index=df.index)

    if "corp_code" in df.columns:
        corp_codes = df["corp_code"].fillna("").astype(str).str.strip().str.zfill(8)
        corp_match = (corp_codes == raw_q) | ((corp_codes == code8_q) if code8_q else False)
        mask = mask | corp_match
        exact_match = exact_match | corp_match

    matched = df[mask].copy()
    if matched.empty:
        return matched

    matched["_exact"] = exact_match.loc[matched.index]
    matched["_prefix"] = (
        norm_names.loc[matched.index].str.startswith(norm_q) if norm_q else False
    )
    matched["_is_listed"] = is_listed.loc[matched.index]

    sort_cols = ["_exact", "_prefix", "_is_listed"]
    ascending = [False, False, False]
    if "modify_date" in matched.columns:
        sort_cols.append("modify_date")
        ascending.append(False)
    if "stock_code" in matched.columns:
        sort_cols.append("stock_code")
        ascending.append(True)
    if "corp_code" in matched.columns:
        sort_cols.append("corp_code")
        ascending.append(True)

    matched = matched.sort_values(by=sort_cols, ascending=ascending).drop(
        columns=["_exact", "_prefix", "_is_listed"]
    )
    if limit is not None:
        matched = matched.head(limit)
    return matched.reset_index(drop=True)


def _normalize_market(val: Any) -> str:
    text = _normalize_text(val).upper()
    if not text:
        return DEFAULT_MARKET
    if "KOSPI" in text or "코스피" in text or "유가" in text or text == "STK":
        return "코스피"
    if "KOSDAQ" in text or "코스닥" in text or text == "KSQ":
        return "코스닥"
    if "KONEX" in text or "코넥스" in text or text == "KNX":
        return "코넥스"
    return DEFAULT_MARKET


def map_to_gics_sector(sector_text: Any) -> str:
    """KRX 업종/산업명을 GICS 11개 표준 섹터 중 하나로 매핑한다. 미매칭 시 '기타' 반환."""
    text = _normalize_text(sector_text)
    if not text or text == DEFAULT_SECTOR:
        return DEFAULT_SECTOR

    for gics_name, keywords in _GICS_KEYWORD_RULES:
        if any(kw in text for kw in keywords):
            return gics_name
    return DEFAULT_SECTOR


def map_induty_to_ksic(induty_code: Any) -> str:
    """
    Open DART 기업개황(company.json)의 표준산업분류 코드(induty_code, 예: '21210', '62010', '70113')
    앞 2자리(중분류)를 기준으로 한국표준산업분류(KSIC) 21개 대분류에 정확히 매핑한다.
    """
    code = _normalize_text(induty_code)
    if not code:
        return DEFAULT_SECTOR

    digits = "".join(ch for ch in code if ch.isdigit())
    if digits:
        prefix = int(digits[:2]) if len(digits) >= 2 else int(digits)
        for low, high, label in _KSIC_RANGES:
            if low <= prefix <= high:
                return label

    # 숫자 매칭이 없고 대분류 알파벳 코드('C', 'J' 등)가 직접 들어온 경우 폴백
    lead_alpha = code[0].upper()
    if lead_alpha in _KSIC_LETTER_MAP:
        return _KSIC_LETTER_MAP[lead_alpha]

    return DEFAULT_SECTOR


def _fetch_krx_sector_from_fdr() -> pd.DataFrame:
    """FinanceDataReader를 통해 KRX 상장사의 시장구분(Market)과 업종(Industry/Sector) 정보를 조회한다."""
    import FinanceDataReader as fdr

    desc_df = pd.DataFrame()
    marcap_df = pd.DataFrame()

    try:
        raw_desc = fdr.StockListing("KRX-DESC")
        if raw_desc is not None and not raw_desc.empty:
            code_col = next((c for c in ("Code", "Symbol", "종목코드") if c in raw_desc.columns), None)
            if code_col:
                if "Industry" in raw_desc.columns and "Products" in raw_desc.columns:
                    primary_col, fallback_col = "Industry", None
                elif "업종" in raw_desc.columns:
                    primary_col = "업종"
                    fallback_col = "주요제품" if "주요제품" in raw_desc.columns else None
                elif "Sector" in raw_desc.columns:
                    primary_col = "Sector"
                    fallback_col = "Industry" if "Industry" in raw_desc.columns else None
                elif "Industry" in raw_desc.columns:
                    primary_col, fallback_col = "Industry", None
                else:
                    primary_col, fallback_col = None, None

                out = pd.DataFrame()
                out["stock_code"] = raw_desc[code_col].astype(str).str.strip().str.zfill(6)
                out["market"] = (
                    raw_desc["Market"].map(_normalize_market)
                    if "Market" in raw_desc.columns
                    else DEFAULT_MARKET
                )
                if primary_col:
                    sec = raw_desc[primary_col].map(_normalize_text)
                    if fallback_col:
                        fb = raw_desc[fallback_col].map(_normalize_text)
                        sec = sec.where(sec != "", fb)
                    out["sector"] = sec
                else:
                    out["sector"] = ""
                desc_df = out[out["stock_code"] != ""].drop_duplicates(subset=["stock_code"], keep="first")
    except Exception:
        pass

    # KRX(Marcap) 목록에서 Market 보강 (우선주 등 KRX-DESC에 누락될 수 있는 종목 보완)
    try:
        raw_krx = fdr.StockListing("KRX")
        if raw_krx is not None and not raw_krx.empty and "Code" in raw_krx.columns:
            m_out = pd.DataFrame()
            m_out["stock_code"] = raw_krx["Code"].astype(str).str.strip().str.zfill(6)
            m_col = "Market" if "Market" in raw_krx.columns else ("MarketId" if "MarketId" in raw_krx.columns else None)
            m_out["market_krx"] = raw_krx[m_col].map(_normalize_market) if m_col else DEFAULT_MARKET
            marcap_df = m_out[m_out["stock_code"] != ""].drop_duplicates(subset=["stock_code"], keep="first")
    except Exception:
        pass

    if not desc_df.empty and not marcap_df.empty:
        merged = pd.merge(marcap_df, desc_df, on="stock_code", how="outer")
        merged["market"] = merged["market"].fillna("").map(_normalize_market)
        merged["market_krx"] = merged["market_krx"].fillna("").map(_normalize_market)
        merged["market"] = merged["market"].where(merged["market"] != DEFAULT_MARKET, merged["market_krx"])
        merged["sector"] = merged["sector"].fillna("").map(_normalize_text)
        return merged[["stock_code", "market", "sector"]].reset_index(drop=True)

    if not desc_df.empty:
        return desc_df[["stock_code", "market", "sector"]].reset_index(drop=True)

    if not marcap_df.empty:
        marcap_df = marcap_df.rename(columns={"market_krx": "market"})
        marcap_df["sector"] = ""
        return marcap_df[["stock_code", "market", "sector"]].reset_index(drop=True)

    return pd.DataFrame(columns=["stock_code", "market", "sector"])


def _fetch_krx_sector_from_kind() -> pd.DataFrame:
    """KRX KIND 상장법인목록 직접 다운로드 폴백 (업종/주요제품 제공)."""
    url = "http://kind.krx.co.kr/corpgeneral/corpList.do?method=download&searchType=13"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    res = requests.get(url, headers=headers, timeout=20)
    res.raise_for_status()

    tables = pd.read_html(io.StringIO(res.text), header=0)
    if not tables or "종목코드" not in tables[0].columns:
        return pd.DataFrame(columns=["stock_code", "market", "sector"])

    df = tables[0]
    out = pd.DataFrame()
    out["stock_code"] = df["종목코드"].astype(str).str.strip().str.zfill(6)
    out["market"] = DEFAULT_MARKET

    sec = df["업종"].map(_normalize_text) if "업종" in df.columns else pd.Series("", index=df.index)
    if "주요제품" in df.columns:
        fb = df["주요제품"].map(_normalize_text)
        sec = sec.where(sec != "", fb)
    out["sector"] = sec
    out = out[out["stock_code"] != ""].drop_duplicates(subset=["stock_code"], keep="first")
    return out.reset_index(drop=True)


def fetch_krx_sector_map() -> pd.DataFrame:
    """코스피/코스닥 상장사의 종목코드별 시장(market)·업종(sector)·GICS 섹터 매핑을 조회한다."""
    info_df = _fetch_krx_sector_from_fdr()
    if info_df.empty:
        try:
            info_df = _fetch_krx_sector_from_kind()
        except Exception:
            info_df = pd.DataFrame(columns=["stock_code", "market", "sector"])

    if info_df.empty:
        return pd.DataFrame(columns=["stock_code", "market", "sector", "gics_sector"])

    info_df = info_df.copy()
    info_df["market"] = info_df["market"].map(_normalize_market)
    info_df["sector"] = info_df["sector"].map(_normalize_text)
    info_df.loc[info_df["sector"] == "", "sector"] = DEFAULT_SECTOR
    info_df["gics_sector"] = info_df["sector"].map(map_to_gics_sector)
    return info_df[["stock_code", "market", "sector", "gics_sector"]].reset_index(drop=True)


def _merge_listed_classification(df: pd.DataFrame, krx_df: pd.DataFrame | None = None) -> pd.DataFrame:
    """상장사 corp_df에 stock_code 기준 market, sector, gics_sector 컬럼을 병합한다."""
    base = df.drop(columns=["market", "sector", "gics_sector"], errors="ignore").copy()
    if krx_df is None:
        krx_df = fetch_krx_sector_map()

    if krx_df is not None and not krx_df.empty:
        merged = base.merge(
            krx_df[["stock_code", "market", "sector", "gics_sector"]],
            on="stock_code",
            how="left",
        )
    else:
        merged = base
        merged["market"] = DEFAULT_MARKET
        merged["sector"] = DEFAULT_SECTOR
        merged["gics_sector"] = DEFAULT_SECTOR

    merged["market"] = merged["market"].map(_normalize_market)
    merged["sector"] = merged["sector"].map(_normalize_text)
    merged.loc[merged["sector"] == "", "sector"] = DEFAULT_SECTOR
    merged["gics_sector"] = merged["sector"].map(map_to_gics_sector)
    return merged


def _download_dart_corp_xml_df() -> pd.DataFrame:
    """Open DART corpCode.xml을 다운로드해 전체 기업(상장+비상장) DataFrame으로 반환한다."""
    if not DART_API_KEY:
        raise ValueError(".env 파일에 DART_API_KEY가 설정되어 있지 않습니다.")

    url = f"{BASE_URL}/corpCode.xml"
    res = requests.get(url, params={"crtfc_key": DART_API_KEY}, timeout=30)
    res.raise_for_status()

    with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
        xml_data = zf.read("CORPCODE.xml")

    root = ET.fromstring(xml_data)
    rows = []
    for item in root.findall("list"):
        raw_corp_code = (item.findtext("corp_code") or "").strip()
        corp_name = (item.findtext("corp_name") or "").strip()
        # 비상장사는 stock_code가 빈 문자열("") 또는 공백(" ")으로 내려오므로 모두 포함
        stock_code = _normalize_text(item.findtext("stock_code"))
        modify_date = (item.findtext("modify_date") or "").strip()
        if raw_corp_code and corp_name:
            rows.append(
                {
                    "corp_code": raw_corp_code.zfill(8),
                    "corp_name": corp_name,
                    "stock_code": stock_code,
                    "modify_date": modify_date,
                }
            )
    return pd.DataFrame(rows)


def update_corp_map(force: bool = False, refresh_sector: bool = False) -> pd.DataFrame:
    """
    상장사 고유번호 목록(data/corp_map.csv)을 로드/갱신한다.
    포함 컬럼: corp_code, corp_name, stock_code, market, sector, gics_sector
    """
    os.makedirs(DATA_DIR, exist_ok=True)
    if os.path.exists(CORP_MAP_PATH) and not force:
        df = pd.read_csv(
            CORP_MAP_PATH,
            dtype={
                "corp_code": str,
                "stock_code": str,
                "market": str,
                "sector": str,
                "gics_sector": str,
            },
        )
        df["corp_code"] = df["corp_code"].astype(str).str.strip().str.zfill(8)
        df["stock_code"] = df["stock_code"].astype(str).str.strip()
        df["corp_name"] = df["corp_name"].astype(str).str.strip()
        df = df[df["stock_code"] != ""].sort_values("stock_code", ascending=True).reset_index(drop=True)

        missing_cols = any(col not in df.columns for col in ("market", "sector", "gics_sector"))
        if refresh_sector or missing_cols:
            krx_df = fetch_krx_sector_map()
            if refresh_sector and krx_df.empty:
                raise RuntimeError(
                    "KRX 시장·섹터 정보를 가져오지 못했습니다. 네트워크 상태를 확인한 뒤 다시 시도해주세요."
                )
            if not krx_df.empty:
                df = _merge_listed_classification(df, krx_df=krx_df)
                df.to_csv(CORP_MAP_PATH, index=False, encoding="utf-8-sig")
            else:
                if "market" not in df.columns:
                    df["market"] = DEFAULT_MARKET
                if "sector" not in df.columns:
                    df["sector"] = DEFAULT_SECTOR
                df["gics_sector"] = df["sector"].map(map_to_gics_sector)
        else:
            df["market"] = df["market"].map(_normalize_market)
            df["sector"] = df["sector"].map(_normalize_text)
            df.loc[df["sector"] == "", "sector"] = DEFAULT_SECTOR
            df["gics_sector"] = df["gics_sector"].map(_normalize_text)
            empty_gics = df["gics_sector"] == ""
            if empty_gics.any():
                df.loc[empty_gics, "gics_sector"] = df.loc[empty_gics, "sector"].map(map_to_gics_sector)

        return df

    all_df = _download_dart_corp_xml_df()
    # 전체 목록(corp_map_all.csv)도 함께 최신화
    if not all_df.empty:
        all_df.to_csv(CORP_MAP_ALL_PATH, index=False, encoding="utf-8-sig")

    listed = all_df[all_df["stock_code"] != ""][["corp_code", "corp_name", "stock_code"]].copy()
    if not listed.empty:
        listed = listed.sort_values("stock_code", ascending=True).reset_index(drop=True)
        listed = _merge_listed_classification(listed)
    else:
        for col in ("market", "sector", "gics_sector"):
            listed[col] = pd.Series(dtype="string")

    listed.to_csv(CORP_MAP_PATH, index=False, encoding="utf-8-sig")
    return listed


def update_sector_info() -> pd.DataFrame:
    """기존 corp_map.csv에 최신 KRX 시장구분(코스피/코스닥), 업종 및 GICS 11 섹터를 병합해 저장한다."""
    return update_corp_map(force=False, refresh_sector=True)


def update_corp_map_all(force: bool = False) -> pd.DataFrame:
    """
    Open DART 전체 기업(상장사 + 비상장사) 목록(data/corp_map_all.csv)을 로드/생성한다.
    비상장사는 최근 공시 변경일(modify_date) 내림차순으로 정렬해 활성 외감법인이 앞쪽에 오도록 한다.
    """
    os.makedirs(DATA_DIR, exist_ok=True)
    if os.path.exists(CORP_MAP_ALL_PATH) and not force:
        df = pd.read_csv(
            CORP_MAP_ALL_PATH,
            dtype={"corp_code": str, "corp_name": str, "stock_code": str, "modify_date": str},
            keep_default_na=False,
        )
        df["corp_code"] = df["corp_code"].astype(str).str.strip().str.zfill(8)
        df["corp_name"] = df["corp_name"].astype(str).str.strip()
        df["stock_code"] = df["stock_code"].map(_normalize_text)
        if "modify_date" not in df.columns:
            df["modify_date"] = ""
        else:
            df["modify_date"] = df["modify_date"].astype(str).str.strip()
        return df

    df = _download_dart_corp_xml_df()
    if not df.empty:
        df.to_csv(CORP_MAP_ALL_PATH, index=False, encoding="utf-8-sig")
    return df


def get_unlisted_corp_map(force: bool = False) -> pd.DataFrame:
    """
    비상장사 목록(stock_code가 비어 있는 기업)을 반환하고,
    SQLite(company_info_cache)에 저장된 induty_code 및 KSIC 대분류를 병합한다.
    아직 조회하지 않은 기업은 '미분류(조회 시 갱신)'으로 표기한다.
    """
    all_df = update_corp_map_all(force=force)
    if all_df.empty:
        return pd.DataFrame(columns=["corp_code", "corp_name", "stock_code", "modify_date", "induty_code", "ksic_major"])

    unlisted = all_df[all_df["stock_code"] == ""].copy()
    # 최근 변경일(활성 외감법인)이 먼저 조회되도록 내림차순 정렬
    if "modify_date" in unlisted.columns:
        unlisted = unlisted.sort_values(
            by=["modify_date", "corp_code"],
            ascending=[False, True],
        ).reset_index(drop=True)

    cached_map = get_all_cached_company_ksic()
    if cached_map:
        unlisted["induty_code"] = unlisted["corp_code"].map(
            lambda c: cached_map.get(c, {}).get("induty_code", "")
        )
        unlisted["ksic_major"] = unlisted["corp_code"].map(
            lambda c: cached_map.get(c, {}).get("ksic_major", UNCLASSIFIED_KSIC) or UNCLASSIFIED_KSIC
        )
    else:
        unlisted["induty_code"] = ""
        unlisted["ksic_major"] = UNCLASSIFIED_KSIC

    return unlisted


def build_unlisted_candidate_pool(
    unlisted_df: pd.DataFrame,
    selected_ksic: str,
    bsns_year: str | None = None,
    max_candidates: int = 60,
) -> list[dict[str, str]]:
    """
    탭 2 비상장사 KSIC 대분류 스캔을 위한 우선순위 후보군을 구성한다.
    우선순위:
      1) 로컬 DB(financials_cache)에 유효 재무제표가 이미 캐싱된 비상장사 (KSIC 일치 우선)
      2) 대표 대형 외감·사업보고서 제출 비상장사 (REPRESENTATIVE_UNLISTED_BY_KSIC)
      3) company_info_cache에 해당 KSIC로 분류된 일반 비상장사
      4) 아직 미분류된 일반 비상장사 (SPC/유동화/조합 제외 우선 -> '(주)'/주식회사 우선)
      5) 잔여 후보군
    """
    if unlisted_df.empty or max_candidates <= 0:
        return []

    is_all_like = selected_ksic in ("전체", UNCLASSIFIED_KSIC)
    valid_fs_codes = get_cached_valid_financial_corp_codes(bsns_year=bsns_year)
    all_year_valid_codes = get_cached_valid_financial_corp_codes(bsns_year=None)
    preferred_valid_codes = valid_fs_codes | all_year_valid_codes

    rep_codes_for_ksic = (
        REPRESENTATIVE_UNLISTED_CODES
        if is_all_like
        else REPRESENTATIVE_UNLISTED_BY_KSIC.get(selected_ksic, [])
    )
    rep_rank = {c: idx for idx, c in enumerate(rep_codes_for_ksic)}

    selected: list[dict[str, str]] = []
    seen: set[str] = set()

    def _add_rows(df_slice: pd.DataFrame, priority_tag: str) -> None:
        if df_slice.empty or len(selected) >= max_candidates:
            return
        for r in df_slice.itertuples():
            code = str(r.corp_code).strip().zfill(8)
            if code in seen:
                continue
            seen.add(code)
            selected.append(
                {
                    "corp_code": code,
                    "corp_name": str(r.corp_name),
                    "induty_code": str(getattr(r, "induty_code", "") or ""),
                    "ksic_major": str(getattr(r, "ksic_major", UNCLASSIFIED_KSIC) or UNCLASSIFIED_KSIC),
                    "priority_source": priority_tag,
                }
            )
            if len(selected) >= max_candidates:
                break

    # 1) DB에 유효 재무제표가 이미 캐싱된 비상장사 (특정 종목 검색 등으로 확보된 우량 후보)
    if preferred_valid_codes:
        cached_fs_df = unlisted_df[unlisted_df["corp_code"].isin(preferred_valid_codes)]
        if not is_all_like:
            cached_fs_exact = cached_fs_df[cached_fs_df["ksic_major"] == selected_ksic]
            _add_rows(cached_fs_exact, "cached_fs_exact")
            cached_fs_unclass = cached_fs_df[cached_fs_df["ksic_major"] == UNCLASSIFIED_KSIC]
            _add_rows(cached_fs_unclass, "cached_fs_unclassified")
        else:
            _add_rows(cached_fs_df, "cached_fs")

    # 2) 대표 대형 외감·사업보고서 제출 비상장사 (KSIC 해당군 우선)
    if rep_codes_for_ksic and len(selected) < max_candidates:
        rep_df = unlisted_df[unlisted_df["corp_code"].isin(rep_rank)].copy()
        if not rep_df.empty:
            rep_df["_rep_order"] = rep_df["corp_code"].map(rep_rank)
            rep_df = rep_df.sort_values("_rep_order", ascending=True).drop(columns=["_rep_order"])
            _add_rows(rep_df, "representative")

    # 3) company_info_cache에 이미 해당 KSIC로 분류된 비상장사 (일반 기업 우선, SPC 후순위)
    if (not is_all_like) and len(selected) < max_candidates:
        ksic_cached = unlisted_df[unlisted_df["ksic_major"] == selected_ksic]
        if not ksic_cached.empty:
            non_spc = ksic_cached[~ksic_cached["corp_name"].map(is_likely_spc_or_shell)]
            _add_rows(non_spc, "cached_ksic")
            spc_only = ksic_cached[ksic_cached["corp_name"].map(is_likely_spc_or_shell)]
            _add_rows(spc_only, "cached_ksic_spc")

    # 4) 미분류 일반 비상장사 (최근 공시 변경일 순, SPC/유동화 제외, '(주)'·주식회사 법인 우선)
    if len(selected) < max_candidates:
        if selected_ksic == UNCLASSIFIED_KSIC:
            base_pool = unlisted_df[unlisted_df["ksic_major"] == UNCLASSIFIED_KSIC]
        elif is_all_like:
            base_pool = unlisted_df
        else:
            base_pool = unlisted_df[unlisted_df["ksic_major"] == UNCLASSIFIED_KSIC]

        # 상위 1,000건 내에서 비-SPC 일반 법인 추출 (대용량 전체 map 비용 절감)
        head_pool = base_pool.head(1000)
        if not head_pool.empty:
            non_spc_mask = ~head_pool["corp_name"].map(is_likely_spc_or_shell)
            normal_pool = head_pool[non_spc_mask]
            corp_prefix_mask = normal_pool["corp_name"].str.contains(
                r"\(주\)|㈜|주식회사", regex=True, na=False
            )
            _add_rows(normal_pool[corp_prefix_mask], "unclassified_corp")
            _add_rows(normal_pool[~corp_prefix_mask], "unclassified_normal")

    return selected


_CORP_CLS_LABELS = {
    "Y": "유가증권(코스피)",
    "K": "코스닥",
    "N": "코넥스",
    "E": "기타(비상장 법인)",
}


def _extract_company_detail(data: dict[str, Any]) -> dict[str, str]:
    """company.json 응답에서 UI 표시용 핵심 기업개황 필드를 추출한다."""
    corp_cls = _normalize_text(data.get("corp_cls")).upper()
    est_raw = _normalize_text(data.get("est_dt"))
    if len(est_raw) == 8 and est_raw.isdigit():
        est_fmt = f"{est_raw[:4]}-{est_raw[4:6]}-{est_raw[6:]}"
    else:
        est_fmt = est_raw
    acc_mt = _normalize_text(data.get("acc_mt"))
    acc_fmt = f"{int(acc_mt)}월 결산" if acc_mt.isdigit() else acc_mt
    return {
        "ceo_nm": _normalize_text(data.get("ceo_nm")),
        "est_dt": est_fmt,
        "adres": _normalize_text(data.get("adres")),
        "hm_url": _normalize_text(data.get("hm_url")),
        "bizr_no": _normalize_text(data.get("bizr_no")),
        "jurir_no": _normalize_text(data.get("jurir_no")),
        "corp_cls": corp_cls,
        "corp_cls_label": _CORP_CLS_LABELS.get(corp_cls, "기타(비상장 법인)"),
        "acc_mt": acc_fmt,
    }


def fetch_company_overview(
    corp_code: str,
    corp_name: str = "",
    force_refresh: bool = False,
    require_detail: bool = False,
) -> dict[str, Any]:
    """
    Open DART 기업개황 API(company.json)에서 induty_code, KSIC 대분류 및
    기본 기업개황(대표자명, 설립일, 주소, 홈페이지, 결산월 등)을 조회해 SQLite에 캐싱한다.
    """
    init_db()
    norm_code = str(corp_code).strip().zfill(8)

    if not force_refresh:
        cached = get_cached_company_info(norm_code)
        if cached is not None:
            cached_detail = cached.get("detail") or {}
            # 상세 개황이 필요한데 구버전 캐시(detail 비어 있음)이고 정상 응답('000')이었다면 1회 보강 조회
            if (not require_detail) or bool(cached_detail) or (cached.get("status") == "013"):
                return {
                    "corp_code": norm_code,
                    "corp_name": cached["corp_name"] or corp_name,
                    "induty_code": cached["induty_code"],
                    "ksic_major": cached["ksic_major"] or UNCLASSIFIED_KSIC,
                    "detail": cached_detail,
                    "status": cached.get("status", "000"),
                    "from_cache": True,
                }

    if not DART_API_KEY:
        return {
            "corp_code": norm_code,
            "corp_name": corp_name,
            "induty_code": "",
            "ksic_major": UNCLASSIFIED_KSIC,
            "detail": {},
            "status": "NO_KEY",
            "from_cache": False,
        }

    url = f"{BASE_URL}/company.json"
    params = {"crtfc_key": DART_API_KEY, "corp_code": norm_code}
    try:
        res = requests.get(url, params=params, timeout=15)
        res.raise_for_status()
        data = res.json()
    except (requests.RequestException, ValueError):
        return {
            "corp_code": norm_code,
            "corp_name": corp_name,
            "induty_code": "",
            "ksic_major": UNCLASSIFIED_KSIC,
            "detail": {},
            "status": "ERROR",
            "from_cache": False,
        }

    status = str(data.get("status", ""))
    if status == "000":
        induty_code = _normalize_text(data.get("induty_code"))
        resolved_name = _normalize_text(data.get("corp_name")) or corp_name
        ksic_major = map_induty_to_ksic(induty_code) if induty_code else DEFAULT_SECTOR
        detail = _extract_company_detail(data)
        save_company_info_cache(
            corp_code=norm_code,
            corp_name=resolved_name,
            induty_code=induty_code,
            ksic_major=ksic_major,
            status="000",
            detail=detail,
        )
        return {
            "corp_code": norm_code,
            "corp_name": resolved_name,
            "induty_code": induty_code,
            "ksic_major": ksic_major,
            "detail": detail,
            "status": "000",
            "from_cache": False,
        }

    if status == "013":
        save_company_info_cache(
            corp_code=norm_code,
            corp_name=corp_name,
            induty_code="",
            ksic_major=DEFAULT_SECTOR,
            status="013",
            detail={},
        )
        return {
            "corp_code": norm_code,
            "corp_name": corp_name,
            "induty_code": "",
            "ksic_major": DEFAULT_SECTOR,
            "detail": {},
            "status": "013",
            "from_cache": False,
        }

    return {
        "corp_code": norm_code,
        "corp_name": corp_name,
        "induty_code": "",
        "ksic_major": UNCLASSIFIED_KSIC,
        "detail": {},
        "status": status,
        "from_cache": False,
    }


def _fetch_financials_internal(
    corp_code: str,
    bsns_year: str,
    reprt_code: str = "11011",
    fs_div: str = "CFS",
    force_refresh: bool = False,
) -> tuple[pd.DataFrame, bool]:
    """
    단일 기업 전체 재무제표 조회 (SQLite 캐시 우선 조회 -> 미스 시 Open DART API 호출).
    반환값: (재무제표 DataFrame, 캐시 적중 여부)
    """
    df, from_cache, _, _ = _fetch_financials_internal_with_status(
        corp_code=corp_code,
        bsns_year=bsns_year,
        reprt_code=reprt_code,
        fs_div=fs_div,
        force_refresh=force_refresh,
    )
    return df, from_cache


def _fetch_financials_internal_with_status(
    corp_code: str,
    bsns_year: str,
    reprt_code: str = "11011",
    fs_div: str = "CFS",
    force_refresh: bool = False,
) -> tuple[pd.DataFrame, bool, str, str]:
    """
    단일 기업 전체 재무제표 조회 + Open DART 응답 상태/오류 메시지 반환.
    반환값: (재무제표 DataFrame, 캐시 적중 여부, status 코드, 오류 메시지)
    """
    init_db()
    norm_corp_code = str(corp_code).strip().zfill(8)
    norm_year = str(bsns_year).strip()

    if not force_refresh:
        cached = get_cached_financials(
            corp_code=norm_corp_code,
            bsns_year=norm_year,
            reprt_code=reprt_code,
            fs_div=fs_div,
        )
        if cached is not None:
            return pd.DataFrame(cached), True, ("000" if cached else "013"), ""

    if not DART_API_KEY:
        return pd.DataFrame(), False, "NO_KEY", ".env에 DART_API_KEY가 설정되어 있지 않습니다."

    url = f"{BASE_URL}/fnlttSinglAcntAll.json"
    params = {
        "crtfc_key": DART_API_KEY,
        "corp_code": norm_corp_code,
        "bsns_year": norm_year,
        "reprt_code": reprt_code,
        "fs_div": fs_div,
    }
    try:
        res = requests.get(url, params=params, timeout=15)
        res.raise_for_status()
        data = res.json()
    except (requests.RequestException, ValueError) as exc:
        return pd.DataFrame(), False, "HTTP_ERROR", f"Open DART 네트워크/응답 오류: {exc}"

    status = str(data.get("status", ""))
    message = str(data.get("message", ""))
    if status == "000":
        records = data.get("list", [])
        save_financials_cache(
            corp_code=norm_corp_code,
            bsns_year=norm_year,
            reprt_code=reprt_code,
            fs_div=fs_div,
            records=records,
            status="000",
        )
        return pd.DataFrame(records), False, "000", ""

    if status == "013":
        # Open DART "조회된 데이타가 없습니다" 응답도 캐싱해 중복 API 호출 방지
        save_financials_cache(
            corp_code=norm_corp_code,
            bsns_year=norm_year,
            reprt_code=reprt_code,
            fs_div=fs_div,
            records=[],
            status="013",
        )
        return pd.DataFrame(), False, "013", ""

    # 인증 오류(010), 호출 한도 초과(020) 등 일시적/설정 오류는 캐싱하지 않고 오류 메시지 전달
    err_detail = f"Open DART API 오류(코드 {status}): {message}" if message else f"Open DART API 오류(코드 {status})"
    return pd.DataFrame(), False, status or "UNKNOWN", err_detail


def fetch_financials(
    corp_code: str,
    bsns_year: str,
    reprt_code: str = "11011",
    fs_div: str = "CFS",
    force_refresh: bool = False,
    fallback_to_ofs: bool = True,
) -> pd.DataFrame:
    """
    단일 기업 전체 재무제표 조회 (fnlttSinglAcntAll)
    reprt_code: 11011(사업보고서), 11012(반기), 11013(1분기), 11014(3분기)
    fs_div: CFS(연결), OFS(별도)
    force_refresh: True면 로컬 SQLite 캐시를 무시하고 API에서 새로 조회
    fallback_to_ofs: True이고 fs_div=='CFS' 결과가 비어 있으면 자동으로 별도(OFS) 재무제표를 조회
    """
    df, _ = _fetch_financials_internal(
        corp_code=corp_code,
        bsns_year=bsns_year,
        reprt_code=reprt_code,
        fs_div=fs_div,
        force_refresh=force_refresh,
    )
    if df.empty and fallback_to_ofs and str(fs_div).upper() == "CFS":
        df_ofs, _ = _fetch_financials_internal(
            corp_code=corp_code,
            bsns_year=bsns_year,
            reprt_code=reprt_code,
            fs_div="OFS",
            force_refresh=force_refresh,
        )
        return df_ofs
    return df


def fetch_financials_with_status(
    corp_code: str,
    bsns_year: str,
    reprt_code: str = "11011",
    force_refresh: bool = False,
    prefer_ofs: bool = False,
) -> tuple[pd.DataFrame, str, bool, str, str]:
    """
    연결(CFS)과 별도(OFS) 재무제표 간 자동 폴백 조회 + API 오류 상태 반환.
    반환값: (재무제표 DataFrame, 구분 라벨, 캐시 적중 여부, status 코드, 오류 메시지)
    """
    order = (("OFS", "별도(OFS)"), ("CFS", "연결(CFS)")) if prefer_ofs else (("CFS", "연결(CFS)"), ("OFS", "별도(OFS)"))
    first_div, first_label = order[0]
    second_div, second_label = order[1]

    df_first, first_cached, first_status, first_err = _fetch_financials_internal_with_status(
        corp_code=corp_code,
        bsns_year=bsns_year,
        reprt_code=reprt_code,
        fs_div=first_div,
        force_refresh=force_refresh,
    )
    if not df_first.empty and "account_nm" in df_first.columns:
        return df_first, first_label, first_cached, "000", ""

    # API 키 없음 / 한도 초과(020) / 네트워크 오류 시 중복 호출을 막고 즉시 오류 반환
    if first_status in ("NO_KEY", "010", "011", "020", "HTTP_ERROR"):
        return pd.DataFrame(), "", False, first_status, first_err

    df_second, second_cached, second_status, second_err = _fetch_financials_internal_with_status(
        corp_code=corp_code,
        bsns_year=bsns_year,
        reprt_code=reprt_code,
        fs_div=second_div,
        force_refresh=force_refresh,
    )
    if not df_second.empty and "account_nm" in df_second.columns:
        return df_second, second_label, second_cached, "000", ""

    final_err = second_err or first_err
    final_status = second_status if second_status not in ("000", "013") else first_status
    return pd.DataFrame(), "", (first_cached and second_cached), final_status, final_err


def fetch_financials_with_fallback(
    corp_code: str,
    bsns_year: str,
    reprt_code: str = "11011",
    force_refresh: bool = False,
    prefer_ofs: bool = False,
) -> tuple[pd.DataFrame, str, bool]:
    """
    연결(CFS)과 별도(OFS) 재무제표 간 자동 폴백 조회.
    - 기본(prefer_ofs=False): CFS 우선 -> 비어 있거나 계정명이 없으면 OFS 자동 폴백
    - prefer_ofs=True: OFS 우선 -> 비어 있으면 CFS 폴백 (비상장사 다수는 OFS만 제출)
    반환값: (재무제표 DataFrame, 재무제표 구분 라벨, 캐시 적중 여부)
    """
    df, label, cached, _, _ = fetch_financials_with_status(
        corp_code=corp_code,
        bsns_year=bsns_year,
        reprt_code=reprt_code,
        force_refresh=force_refresh,
        prefer_ofs=prefer_ofs,
    )
    return df, label, cached


def fetch_financials_pair(
    corp_code: str,
    bsns_year: str,
    reprt_code: str = "11011",
    force_refresh: bool = False,
) -> tuple[pd.DataFrame, pd.DataFrame, bool]:
    """
    연결(CFS)과 별도(OFS) 재무제표를 모두 SQLite 캐시 우선으로 조회한다.
    제약·바이오 법차손·매출 30억 요건 등 별도 기준 산출이 필요한 분석에 사용한다.
    반환값: (df_cfs, df_ofs, 모두_캐시_적중_여부)
    """
    df_cfs, cfs_cached = _fetch_financials_internal(
        corp_code=corp_code,
        bsns_year=bsns_year,
        reprt_code=reprt_code,
        fs_div="CFS",
        force_refresh=force_refresh,
    )
    df_ofs, ofs_cached = _fetch_financials_internal(
        corp_code=corp_code,
        bsns_year=bsns_year,
        reprt_code=reprt_code,
        fs_div="OFS",
        force_refresh=force_refresh,
    )
    return df_cfs, df_ofs, (cfs_cached and ofs_cached)


# AI 공시 요약용 주요 공시 필터 키워드
MAJOR_DISCLOSURE_KEYWORDS = (
    "기술이전",
    "라이선스",
    "기술수출",
    "단일판매",
    "공급계약",
    "전환사채",
    "신주인수권부사채",
    "교환사채",
    "유상증자",
    "무상증자",
    "자기주식",
    "주식소각",
    "감자",
    "소송",
    "우발",
    "채무보증",
    "담보제공",
    "임상",
    "품목허가",
    "합병",
    "분할",
    "영업양수",
    "영업양도",
    "최대주주",
    "특수관계인",
    "감사보고서",
    "사업보고서",
    "반기보고서",
    "분기보고서",
    "기재정정",
    "횡령",
    "배임",
    "관리종목",
    "상장적격성",
)

# 사업보고서 원문 발췌용 4대 주제 키워드
REPORT_SECTION_KEYWORDS: dict[str, tuple[str, ...]] = {
    "주요 매출처·고객 집중도": (
        "주요 매출처",
        "주요 고객",
        "단일 고객",
        "주요고객",
        "매출처",
        "원재료",
        "주요 거래처",
    ),
    "연구개발비·개발비 자산화 주석": (
        "연구개발비용",
        "연구개발비",
        "경상연구개발비",
        "개발비",
        "무형자산",
        "자산화",
        "손상차손",
    ),
    "우발부채·소송·약정사항": (
        "우발부채",
        "우발채무",
        "계류 중인 소송",
        "소송사건",
        "지급보증",
        "약정사항",
        "전환사채",
        "신주인수권부사채",
        "전환가액",
        "리픽싱",
    ),
    "감사의견·핵심감사사항(KAM)": (
        "핵심감사사항",
        "감사의견",
        "강조사항",
        "계속기업",
        "독립된 감사인의 감사보고서",
    ),
}


def fetch_recent_disclosures(
    corp_code: str,
    bgn_de: str | None = None,
    end_de: str | None = None,
    major_only: bool = True,
    max_items: int = 40,
) -> list[dict[str, str]]:
    """
    Open DART 공시검색 API(list.json)를 호출해 최근 1년 내 공시 목록을 조회한다.
    major_only=True이면 기술이전·단일판매·CB/BW·유상증자·자사주 소각·소송·정기보고서 등
    핵심 공시를 우선 선별해 제목(report_nm), 접수일자(rcept_dt), 접수번호(rcept_no)를 반환한다.
    """
    if not DART_API_KEY:
        return []

    norm_code = str(corp_code).strip().zfill(8)
    today = datetime.today()
    end_str = (end_de or today.strftime("%Y%m%d")).replace("-", "").strip()
    bgn_str = (bgn_de or (today - timedelta(days=365)).strftime("%Y%m%d")).replace("-", "").strip()

    url = f"{BASE_URL}/list.json"
    params = {
        "crtfc_key": DART_API_KEY,
        "corp_code": norm_code,
        "bgn_de": bgn_str,
        "end_de": end_str,
        "page_no": 1,
        "page_count": 100,
    }
    try:
        res = requests.get(url, params=params, timeout=15)
        res.raise_for_status()
        data = res.json()
    except (requests.RequestException, ValueError):
        return []

    if str(data.get("status", "")) != "000":
        return []

    raw_list = data.get("list", [])
    items: list[dict[str, str]] = []
    for row in raw_list:
        report_nm = _normalize_text(row.get("report_nm"))
        rcept_dt = _normalize_text(row.get("rcept_dt"))
        rcept_no = _normalize_text(row.get("rcept_no"))
        flr_nm = _normalize_text(row.get("flr_nm"))
        rm = _normalize_text(row.get("rm"))
        if not report_nm or not rcept_no:
            continue
        items.append(
            {
                "report_nm": report_nm,
                "rcept_dt": rcept_dt,
                "rcept_no": rcept_no,
                "flr_nm": flr_nm,
                "rm": rm,
            }
        )

    if not major_only:
        return items[:max_items]

    major_items = [
        item
        for item in items
        if any(kw in item["report_nm"] for kw in MAJOR_DISCLOSURE_KEYWORDS)
    ]
    # 주요 공시 키워드에 걸리지 않았더라도 최근 공시 일부를 보조로 포함해 빈 결과 방지
    if len(major_items) < 10:
        seen = {it["rcept_no"] for it in major_items}
        for it in items:
            if it["rcept_no"] not in seen:
                major_items.append(it)
                seen.add(it["rcept_no"])
            if len(major_items) >= min(20, max_items):
                break

    return major_items[:max_items]


def find_business_report_rcept_no(
    corp_code: str,
    bsns_year: str,
    disclosures: list[dict[str, str]] | None = None,
) -> str:
    """
    특정 사업연도의 사업보고서(또는 최신 정기보고서) 접수번호(rcept_no)를 찾는다.
    최근 1년 공시 목록에 해당 연도 사업보고서가 없으면 대상 연도 다음 해 1~6월 구간을 추가 검색한다.
    """
    target_tag = f"({str(bsns_year).strip()}."

    def _pick_from_list(items: list[dict[str, str]]) -> str:
        # 1순위: 대상 사업연도 사업보고서
        for it in items:
            nm = it.get("report_nm", "")
            if "사업보고서" in nm and target_tag in nm:
                return it.get("rcept_no", "")
        # 2순위: 임의의 최신 사업보고서
        for it in items:
            if "사업보고서" in it.get("report_nm", ""):
                return it.get("rcept_no", "")
        # 3순위: 최신 반기/분기보고서 또는 감사보고서
        for it in items:
            nm = it.get("report_nm", "")
            if any(k in nm for k in ("감사보고서", "반기보고서", "분기보고서")):
                return it.get("rcept_no", "")
        return ""

    if disclosures:
        found = _pick_from_list(disclosures)
        if found:
            return found

    # 대상 사업연도의 사업보고서 제출 시기(bsns_year+1년 1~6월) 추가 조회
    try:
        yr = int(str(bsns_year).strip())
        extra = fetch_recent_disclosures(
            corp_code=corp_code,
            bgn_de=f"{yr + 1}0101",
            end_de=f"{yr + 1}0630",
            major_only=False,
            max_items=50,
        )
        found = _pick_from_list(extra)
        if found:
            return found
    except ValueError:
        pass

    return ""


def _decode_xml_bytes(raw_bytes: bytes) -> str:
    for enc in ("utf-8", "cp949", "euc-kr"):
        try:
            return raw_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="ignore")


def _strip_markup_to_text(raw_markup: str) -> str:
    """XML/HTML 태그와 불필요한 공백을 제거해 읽기 좋은 평문으로 변환한다."""
    # script/style 블록 제거
    cleaned = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", raw_markup)
    # 블록/셀 구분 태그는 공백 또는 줄바꿈으로 치환
    cleaned = re.sub(r"(?i)</(p|div|tr|li|h[1-6]|br|table)>", "\n", cleaned)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = html.unescape(cleaned)
    # 연속 공백·빈 줄 정리
    cleaned = re.sub(r"[ \t\r\f\v]+", " ", cleaned)
    cleaned = re.sub(r"\n\s*\n+", "\n", cleaned)
    return cleaned.strip()


def _extract_keyword_excerpts(
    full_text: str,
    keywords: tuple[str, ...],
    max_chars: int = 2500,
    window_before: int = 180,
    window_after: int = 650,
) -> str:
    """본문 텍스트에서 키워드 주변 문맥을 중복 없이 발췌하고 최대 글자 수를 제한한다."""
    if not full_text:
        return ""

    spans: list[tuple[int, int]] = []
    text_len = len(full_text)

    for kw in keywords:
        start_pos = 0
        hits_for_kw = 0
        while hits_for_kw < 3:
            idx = full_text.find(kw, start_pos)
            if idx == -1:
                break
            s = max(0, idx - window_before)
            e = min(text_len, idx + len(kw) + window_after)
            spans.append((s, e))
            start_pos = idx + len(kw) + 400
            hits_for_kw += 1

    if not spans:
        return ""

    # 겹치는 구간 병합
    spans.sort(key=lambda x: x[0])
    merged: list[tuple[int, int]] = [spans[0]]
    for s, e in spans[1:]:
        prev_s, prev_e = merged[-1]
        if s <= prev_e + 50:
            merged[-1] = (prev_s, max(prev_e, e))
        else:
            merged.append((s, e))

    chunks: list[str] = []
    total = 0
    for s, e in merged:
        snippet = full_text[s:e].strip()
        if not snippet:
            continue
        remaining = max_chars - total
        if remaining <= 80:
            break
        if len(snippet) > remaining:
            snippet = snippet[:remaining].rstrip() + "..."
        chunks.append(snippet)
        total += len(snippet) + 5

    return "\n---\n".join(chunks)


def fetch_report_sections(
    rcept_no: str,
    max_chars_per_section: int = 2500,
) -> dict[str, str]:
    """
    Open DART 공시서류 원본파일 API(document.xml) 압축 파일을 내려받아 텍스트를 추출한 뒤,
    4개 핵심 주석·감사 영역 키워드 주변 본문만 발췌해 반환한다.
    """
    norm_rcept = _normalize_text(rcept_no)
    empty_sections = {name: "" for name in REPORT_SECTION_KEYWORDS}
    if not DART_API_KEY or not norm_rcept:
        return empty_sections

    url = f"{BASE_URL}/document.xml"
    try:
        res = requests.get(
            url,
            params={"crtfc_key": DART_API_KEY, "rcept_no": norm_rcept},
            timeout=30,
        )
        res.raise_for_status()
    except requests.RequestException:
        return empty_sections

    try:
        with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
            xml_names = [n for n in zf.namelist() if n.lower().endswith((".xml", ".htm", ".html"))]
            if not xml_names:
                xml_names = zf.namelist()
            # 가장 큰 본문 XML 파일(사업보고서/감사보고서 본문) 포함 상위 3개 파일 병합
            xml_names.sort(key=lambda n: zf.getinfo(n).file_size, reverse=True)
            texts = []
            for name in xml_names[:3]:
                raw = zf.read(name)
                decoded = _decode_xml_bytes(raw)
                texts.append(_strip_markup_to_text(decoded))
            full_text = "\n".join(texts)
    except (zipfile.BadZipFile, OSError, ValueError):
        return empty_sections

    sections: dict[str, str] = {}
    for sec_name, kw_tuple in REPORT_SECTION_KEYWORDS.items():
        sections[sec_name] = _extract_keyword_excerpts(
            full_text=full_text,
            keywords=kw_tuple,
            max_chars=max_chars_per_section,
        )
    return sections
