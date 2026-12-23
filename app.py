import html as html_lib
import json
import os
import re
from datetime import datetime

import pandas as pd
import streamlit as st

from ai_analyzer import analyze_disclosures
from dart_client import (
    DEFAULT_MARKET,
    DEFAULT_SECTOR,
    GICS_SECTORS,
    KSIC_MAJOR_CATEGORIES,
    REPRESENTATIVE_UNLISTED_BY_KSIC,
    UNCLASSIFIED_KSIC,
    build_unlisted_candidate_pool,
    fetch_company_overview,
    fetch_financials_pair,
    fetch_financials_with_fallback,
    fetch_financials_with_status,
    get_unlisted_corp_map,
    search_corps_by_query,
    update_corp_map,
    update_corp_map_all,
    update_sector_info,
)
from db import (
    get_ai_cache_stats,
    get_cache_stats,
    get_cached_ai_summary,
    get_company_cache_stats,
)
from macro_data import get_macro_snapshot
from market_data import get_market_data
from metrics import (
    calculate_basic_metrics,
    calculate_bio_metrics,
    calculate_f_score_details,
    calculate_total_score,
    calculate_valuation_metrics,
    compute_rim_valuation,
)

# 대표 대형주 종목코드 목록 (테스트 스캔 시 재무 데이터가 충실한 주요 상장사 우선 포함)
REPRESENTATIVE_STOCK_CODES = [
    "000270",  # 기아
    "000660",  # SK하이닉스
    "005380",  # 현대자동차
    "005490",  # POSCO홀딩스
    "005930",  # 삼성전자
    "006400",  # 삼성SDI
    "010130",  # 고려아연
    "012330",  # 현대모비스
    "012450",  # 한화에어로스페이스
    "028260",  # 삼성물산
    "033780",  # 케이티앤지
    "034020",  # 두산에너빌리티
    "035420",  # NAVER
    "035720",  # 카카오
    "051910",  # LG화학
    "066570",  # LG전자
    "068270",  # 셀트리온
    "207940",  # 삼성바이오로직스
    "259960",  # 크래프톤
    "373220",  # LG에너지솔루션
]

SPAC_PATTERN = r"스팩|기업인수목적"
ALL_LABEL = "전체"
UNLISTED_DIRECT_SEARCH_LABEL = "전체 비상장사(기업명/코드로 바로 찾기)"
HEALTHCARE_GICS = "헬스케어 (Health Care)"
BIO_KSIC_CATEGORIES = {"C. 제조업", "M. 전문, 과학 및 기술 서비스업"}
BIO_NAME_KEYWORDS = ("바이오", "제약", "셀", "테라퓨틱스", "파마", "약품", "메디칼", "메디컬", "헬스케어")
BIO_SECTOR_KEYWORDS = ("의약", "의료용", "바이오", "제약", "자연과학 및 공학 연구개발")
LISTED_SORT_OPTIONS = [
    "종합점수 높은 순",
    "F-Score 높은 순",
    "GP/A 높은 순",
    "안전마진(저평가) 높은 순",
]
UNLISTED_SORT_OPTIONS = [
    "종합점수 높은 순",
    "F-Score 높은 순",
    "GP/A 높은 순",
    "ROE 높은 순",
]
INTERNAL_META_COLS = ["_rim_equity", "_rim_roe", "_rim_shares", "_rim_close"]
PASSED_STOCKS_PATH = os.path.join("data", "passed_stocks.json")
BIO_DISPLAY_COLS = ["개발비자산화(%)", "Cash_Runway(년)", "법차손비율(%)", "매출30억요건"]

# 화면 표시 전용 짧은 컬럼명 매핑 (CSV 다운로드에는 원본 전체 컬럼 유지)
DISPLAY_COL_RENAME = {
    "F-Score(평가항목)": "평가항목",
    "20일일평균거래대금(억)": "거래대금(억)",
    "외인순매수20일(억)": "외인20일(억)",
    "기관순매수20일(억)": "기관20일(억)",
    "총자산증가율_CMA(%)": "자산증가율(%)",
    "재고자산증가율(%)": "재고증가율(%)",
}


@st.cache_data(ttl=3600, show_spinner=False)
def load_corp_map() -> pd.DataFrame:
    """상장사 고유번호·시장·업종·GICS 섹터 매핑 테이블을 로드한다."""
    return update_corp_map()


@st.cache_data(ttl=3600, show_spinner=False)
def load_corp_map_all() -> pd.DataFrame:
    """상장사+비상장사 전체 기업 목록(data/corp_map_all.csv)을 로드한다."""
    return update_corp_map_all()


@st.cache_data(ttl=600, show_spinner=False)
def load_unlisted_corp_map() -> pd.DataFrame:
    """비상장사 목록과 SQLite 캐시된 KSIC 대분류를 병합해 로드한다."""
    return get_unlisted_corp_map()


@st.cache_data(ttl=1800, show_spinner=False)
def load_market_data_cached(stock_code: str) -> dict:
    """종목코드별 최근 영업일 시장·수급 데이터를 캐시 조회한다."""
    return get_market_data(stock_code, force_refresh=False)


def fetch_market_snapshot(stock_code: str, force_refresh: bool = False) -> dict:
    if force_refresh:
        return get_market_data(stock_code, force_refresh=True)
    return load_market_data_cached(stock_code)


def get_sector_options(corp_df: pd.DataFrame) -> tuple[list[str], dict[str, int]]:
    """스팩을 제외한 상장사 기준 세부 업종 목록('전체' 우선, 종목 수 내림차순, '기타' 후순위)을 반환한다."""
    if corp_df.empty or "sector" not in corp_df.columns:
        return [ALL_LABEL], {ALL_LABEL: 0}

    non_spac = corp_df[~corp_df["corp_name"].str.contains(SPAC_PATTERN, case=False, na=False)]
    counts = non_spac["sector"].fillna(DEFAULT_SECTOR).value_counts()

    ordered_sectors = [s for s in counts.index.tolist() if s != DEFAULT_SECTOR]
    if DEFAULT_SECTOR in counts.index:
        ordered_sectors.append(DEFAULT_SECTOR)

    options = [ALL_LABEL] + ordered_sectors
    count_map = {ALL_LABEL: int(len(non_spac))}
    for s in ordered_sectors:
        count_map[s] = int(counts[s])
    return options, count_map


def select_scan_targets(
    corp_df: pd.DataFrame,
    limit: int,
    scan_mode: str,
    sector: str = ALL_LABEL,
    markets: list[str] | None = None,
    gics_sector: str = ALL_LABEL,
) -> pd.DataFrame:
    """시장·섹터·GICS 필터와 스캔 대상 모드에 따라 SPAC을 제외하고 종목코드 오름차순으로 대상을 선정한다."""
    if corp_df.empty:
        return corp_df

    filtered = corp_df[~corp_df["corp_name"].str.contains(SPAC_PATTERN, case=False, na=False)].copy()
    if markets is not None and "market" in filtered.columns:
        filtered = filtered[filtered["market"].isin(markets)]
    if sector and sector != ALL_LABEL and "sector" in filtered.columns:
        filtered = filtered[filtered["sector"] == sector]
    if gics_sector and gics_sector != ALL_LABEL and "gics_sector" in filtered.columns:
        filtered = filtered[filtered["gics_sector"] == gics_sector]

    filtered = filtered.sort_values("stock_code", ascending=True).reset_index(drop=True)
    if filtered.empty:
        return filtered

    if scan_mode == "무작위 추출":
        sample_n = min(limit, len(filtered))
        return (
            filtered.sample(n=sample_n)
            .sort_values("stock_code", ascending=True)
            .reset_index(drop=True)
        )

    # 대표 대형주 포함 (종목코드 순)
    is_rep = filtered["stock_code"].isin(REPRESENTATIVE_STOCK_CODES)
    rep_df = filtered[is_rep].sort_values("stock_code", ascending=True)
    rest_df = filtered[~is_rep].sort_values("stock_code", ascending=True)

    if len(rep_df) >= limit:
        selected = rep_df.head(limit)
    else:
        remain = limit - len(rep_df)
        selected = pd.concat([rep_df, rest_df.head(remain)], ignore_index=True)

    return selected.sort_values("stock_code", ascending=True).reset_index(drop=True)


def _apply_rim_recalculation(df: pd.DataFrame, required_return: float) -> pd.DataFrame:
    """사이드바 요구수익률(r) 변경 시 스캔 결과를 재스캔 없이 즉시 재계산한다."""
    if not all(col in df.columns for col in INTERNAL_META_COLS):
        return df

    rim_prices: list[int | None] = []
    margins: list[float | None] = []
    for eq, roe, shares, close_price in zip(
        df["_rim_equity"],
        df["_rim_roe"],
        df["_rim_shares"],
        df["_rim_close"],
    ):
        eq_val = None if pd.isna(eq) else eq
        roe_val = None if pd.isna(roe) else roe
        shares_val = None if pd.isna(shares) else shares
        close_val = None if pd.isna(close_price) else close_price

        rim_p, mos = compute_rim_valuation(
            equity=eq_val,
            roe_pct=roe_val,
            shares=shares_val,
            close_price=close_val,
            required_return=required_return,
        )
        rim_prices.append(rim_p)
        margins.append(mos)

    updated = df.copy()
    updated["RIM적정주가"] = rim_prices
    updated["안전마진(%)"] = margins

    # 안전마진 변화에 따라 종합점수·등급·판정도 즉시 재산출
    if "F-Score" in updated.columns:
        new_scores: list[float] = []
        new_grades: list[str] = []
        new_verdicts: list[str] = []
        for idx in range(len(updated)):
            row_dict = updated.iloc[idx].to_dict()
            s_res = calculate_total_score(
                basic_metrics=row_dict,
                valuation_metrics=row_dict,
                is_listed=True,
            )
            new_scores.append(s_res["종합점수"])
            new_grades.append(s_res["등급"])
            new_verdicts.append(s_res["판정"])
        updated["종합점수"] = new_scores
        updated["등급"] = new_grades
        updated["판정"] = new_verdicts

    return updated


def prepare_ranked_results(
    raw_df: pd.DataFrame,
    top_n: int,
    exclude_red_flags: bool = False,
    selected_grades: list[str] | None = None,
    min_trading_value: float = 0.0,
    sort_by: str = "종합점수 높은 순",
    required_return: float = 8.0,
    is_unlisted: bool = False,
) -> tuple[pd.DataFrame, int]:
    """
    요구수익률(r) 반영 RIM·종합점수 재계산, 경고신호·등급별 체크박스·최소 거래대금 필터, 정렬 기준 적용 후 상위 N개 기업을 추출한다.
    비상장사(is_unlisted=True)인 경우 최소 거래대금·시가총액·주가/수급·RIM 재계산 등 상장사 전용 필터를 일체 적용하지 않는다.
    반환값: (상위 N개 표시용 DataFrame, 필터 통과 전체 기업 수)
    """
    if raw_df.empty:
        return raw_df.drop(columns=INTERNAL_META_COLS, errors="ignore").copy(), 0

    df = raw_df.copy() if is_unlisted else _apply_rim_recalculation(raw_df, required_return=required_return)

    if exclude_red_flags and "경고신호" in df.columns:
        df = df[df["경고신호"] == "양호"]

    if selected_grades is not None and "등급" in df.columns:
        df = df[df["등급"].isin(selected_grades)]

    # 상장사 전용 유동성 필터(최소 거래대금)는 비상장사에는 절대 적용하지 않음
    if (not is_unlisted) and min_trading_value > 0 and "20일일평균거래대금(억)" in df.columns:
        tv_num = pd.to_numeric(df["20일일평균거래대금(억)"], errors="coerce")
        df = df[tv_num >= min_trading_value]

    if df.empty:
        return df.drop(columns=INTERNAL_META_COLS, errors="ignore"), 0

    effective_sort_by = (
        "종합점수 높은 순" if (is_unlisted and sort_by == "안전마진(저평가) 높은 순") else sort_by
    )
    sort_priority_map = {
        "종합점수 높은 순": ["종합점수", "F-Score", "GP/A(%)", "안전마진(%)", "ROE(%)"],
        "F-Score 높은 순": ["F-Score", "종합점수", "GP/A(%)", "안전마진(%)", "ROE(%)"],
        "GP/A 높은 순": ["GP/A(%)", "종합점수", "F-Score", "안전마진(%)", "ROE(%)"],
        "안전마진(저평가) 높은 순": ["안전마진(%)", "종합점수", "F-Score", "GP/A(%)", "ROE(%)"],
        "ROE 높은 순": ["ROE(%)", "종합점수", "F-Score", "GP/A(%)"],
    }
    sort_cols = [
        c for c in sort_priority_map.get(effective_sort_by, sort_priority_map["종합점수 높은 순"]) if c in df.columns
    ]
    if sort_cols:
        df = df.sort_values(
            by=sort_cols,
            ascending=[False] * len(sort_cols),
            na_position="last",
        ).reset_index(drop=True)

    total_after_filter = len(df)
    clean_df = df.drop(columns=INTERNAL_META_COLS, errors="ignore")
    return clean_df.head(top_n).reset_index(drop=True), total_after_filter


def _fmt_pct(val: float | None, signed: bool = False) -> str:
    if val is None or pd.isna(val):
        return "N/A"
    return f"{val:+.1f}%" if signed else f"{val:.1f}%"


def _fmt_eok(val: float | None, signed: bool = False) -> str:
    if val is None or pd.isna(val):
        return "N/A"
    return f"{val:+,.1f}억" if signed else f"{val:,.1f}억"


def _fmt_won(val: int | float | None) -> str:
    if val is None or pd.isna(val):
        return "N/A"
    return f"{int(round(val)):,}원"


def _fmt_mult(val: float | None) -> str:
    if val is None or pd.isna(val):
        return "N/A"
    return f"{val:.2f}배"


def _fmt_runway_cell(val) -> str | None:
    """DataFrame 표시용 Cash Runway 문자열 포맷 (문자열/숫자 혼합으로 인한 Arrow 직렬화 오류 방지)."""
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    if isinstance(val, (int, float)):
        return f"{val:.2f}년"
    return str(val)


def _fmt_runway_kpi(val) -> str:
    formatted = _fmt_runway_cell(val)
    return formatted if formatted is not None else "N/A"


def is_bio_company(corp_name: str = "", gics_sector: str = "", sector: str = "") -> bool:
    """헬스케어 섹터 또는 바이오/제약 관련 기업명·업종 여부를 판별한다."""
    if gics_sector == HEALTHCARE_GICS:
        return True
    name_str = str(corp_name or "")
    if any(kw in name_str for kw in BIO_NAME_KEYWORDS):
        return True
    sector_str = str(sector or "")
    if any(kw in sector_str for kw in BIO_SECTOR_KEYWORDS):
        return True
    return False


def _merge_red_flags(base_flag_text: str, extra_flags: list[str]) -> str:
    """기본 경고신호 문자열과 바이오 전용 경고신호 목록을 중복 없이 합친다."""
    flags: list[str] = []
    if base_flag_text and base_flag_text != "양호":
        flags.extend([f.strip() for f in base_flag_text.split(",") if f.strip()])
    for f in extra_flags:
        if f and f not in flags:
            flags.append(f)
    return ", ".join(flags) if flags else "양호"


METRIC_HELP: dict[str, str] = {
    "종합점수": "퀄리티(40점) + 안정성(25점) + 밸류(25점) + 유동성·수급(10점)을 합산한 100점 만점 점수입니다. S(85↑), A(70↑), B(55↑), C(55↓).",
    "등급": "퀄리티(40점) + 안정성(25점) + 밸류(25점) + 유동성·수급(10점)을 합산한 100점 만점 점수입니다. S(85↑), A(70↑), B(55↑), C(55↓).",
    "판정": "종합점수와 회계·바이오 경고신호를 결합한 최종 1차 스크리닝 판정(✅ 통과 / ⚠️ 주의 / ❌ 탈락)입니다.",
    "F-Score": "피오트로스키 재무 건전성 점수(0~9점). 수익성·재무레버리지·영업효율성 9가지를 평가하며, 7점 이상이면 우량, 3점 이하면 주의로 해석합니다.",
    "GP/A(%)": "총자산 대비 매출총이익 비율(노비 마르크스 수익성 지표). 자산을 얼마나 효율적으로 굴려 본업에서 돈을 버는지 보여주며, 높을수록(보통 20%↑) 좋습니다.",
    "ROE(%)": "자기자본이익률. 주주 돈으로 얼마나 이익을 냈는지 나타냅니다. 부채가 과도하지 않으면서 10~15% 이상 꾸준히 유지되면 우수합니다.",
    "RMW(%)": "영업이익의 질·수익성을 보는 지표로, 높을수록 본업 경쟁력과 마진 체력이 강함을 의미합니다.",
    "FCF(억원)": "잉여현금흐름(영업현금흐름 - 설비투자). 실제로 회사에 남아 배당·부채상환·재투자에 쓸 수 있는 현금이며, (+)가 지속될수록 안전합니다.",
    "순현금(억원)": "보유 현금성 자산에서 총차입금을 뺀 금액. (+)면 사실상 무차입 경영 상태로 금리 상승기나 위기에 강합니다.",
    "부채비율(%)": "자기자본 대비 총부채 비율. 보통 100% 이하를 안정적, 200% 초과 시 재무 부담 주의 구간으로 봅니다.",
    "유동비율(%)": "유동자산 ÷ 유동부채 × 100. 단기 채무 상환 여력을 나타내며 보통 100~150% 이상을 안정적으로 봅니다.",
    "발생액비율(%)": "(당기순이익 - 영업현금흐름) ÷ 총자산. 수치가 높을수록(+) 현금 없는 장부상 이익일 가능성이 크므로 주의(보통 10%↑ 경고)가 필요합니다.",
    "RIM적정주가": "초과이익모형(RIM)으로 계산한 내재가치와 현재가 대비 상승 여력입니다. 안전마진이 (+)로 클수록 저평가 구간, (-)면 고평가 구간으로 해석합니다.",
    "안전마진(%)": "초과이익모형(RIM)으로 계산한 내재가치와 현재가 대비 상승 여력입니다. 안전마진이 (+)로 클수록 저평가 구간, (-)면 고평가 구간으로 해석합니다.",
    "개발비자산화(%)": "총 R&D 지출 중 비용이 아닌 무형자산(개발비)으로 처리한 비중. 30% 초과 시 이익 부풀리기·손상차손 리스크를 점검하세요.",
    "Cash_Runway(년)": "보유 현금으로 영업현금 적자를 버틸 수 있는 기간. 1.5년 미만이면 유상증자·CB 발행 위험이 커집니다.",
    "법차손비율(%)": "자기자본 대비 법인세비용차감전계속사업손실 비율(별도 기준). 50% 초과가 반복되면 코스닥 관리종목 지정 리스크가 있습니다.",
    "매출30억요건": "코스닥 상장 유지 기준(별도 연 매출 30억원 이상) 충족 여부입니다. 미달 시 관리종목 지정 리스크가 있습니다.",
    "외인수급": "최근 20거래일 누적 순매수 금액. (+)가 클수록 메이저 수급이 유입되고 있음을 뜻합니다.",
    "기관수급": "최근 20거래일 누적 순매수 금액. (+)가 클수록 메이저 수급이 유입되고 있음을 뜻합니다.",
    "거래대금": "최근 20거래일 일평균 거래대금(억원). 값이 클수록 유동성이 풍부해 매매 체결이 원활합니다.",
    "현재가": "최근 영업일 종가 기준 주가입니다.",
    "시총(억원)": "최근 영업일 종가 × 상장주식수 기준 시가총액(억원)입니다.",
    "PER": "주가수익비율(시가총액 ÷ 당기순이익). 낮을수록 이익 대비 주가가 저렴함을 의미합니다.",
    "PBR": "주가순자산비율(시가총액 ÷ 자기자본). 1배 미만이면 장부가치 대비 저평가 영역으로 봅니다.",
    "P/CF": "주가현금흐름비율(시가총액 ÷ 영업현금흐름). 회계 왜곡을 제외한 현금창출력 대비 저평가 여부를 봅니다.",
    "EV/EBITDA": "기업가치(시총 - 순현금) ÷ 세전·이자·감가상각 전 영업이익. 낮을수록 현금창출력 대비 기업가치가 저렴함을 의미합니다.",
    "매출성장률(%)": "전기 대비 매출액 성장률(%). (+)가 꾸준히 유지되면 본업 외형 성장이 뒷받침되고 있음을 뜻합니다.",
    "영업이익률(%)": "매출액 대비 영업이익 비율. 높을수록 본업의 가격 결정력과 비용 통제력이 우수합니다.",
    "총자산증가율_CMA(%)": "전기 대비 총자산 증가율(Fama-French CMA 지표). 과도한 외형 팽창·무리한 투자 여부를 점검합니다.",
    "OCF(억원)": "영업활동현금흐름. 본업에서 실제로 유입된 현금이며 (+)가 유지되는 것이 기본입니다.",
    "재고자산증가율(%)": "전기 대비 재고자산 증가율. 매출성장률보다 15%p 이상 높으면 재고 적체·충당금 리스크를 점검하세요.",
    "선급금비중(%)": "총자산 대비 선급금·기타채권 비중. 비정상적으로 높으면 자금 유출·회수 리스크를 확인해야 합니다.",
    "경고신호": "영업적자·OCF 음수·발생액 과다·재고 급증·고부채·바이오 관리종목 리스크 등 회계/재무 이상 징후 자동 점검 결과입니다.",
    "시장신호등": "월봉 종가가 10개월 이동평균선(10MA) 이상이면 상승장(🟢 위험자산 선호), 미만이면 하락장(🔴 보수적 대응)으로 판별합니다.",
    "원달러": "달러 대비 원화 환율. 고환율(1,400원↑)은 수출주 실적에 우호적이나 수입 원가 비중이 높은 내수주에는 부담이 될 수 있습니다.",
    "미국채10Y": "글로벌 무위험 할인율 기준. 4.5% 이상 고금리 구간에서는 고PER 성장주에 부담이 커지고 가치주·금융주에 상대적으로 유리합니다.",
    "WTI": "글로벌 원자재·인플레이션 핵심 변수. 고유가($85↑)는 에너지·정유 업종에 우호적이나 항공·제조 업종 마진에는 부담이 됩니다.",
}


def _build_metric_column_config(include_identity_cols: bool = True) -> dict:
    """결과 표에 공통으로 적용할 숫자·진행률 컬럼 포맷과 툴팁(help)을 생성한다."""
    config: dict = {}
    if include_identity_cols:
        config.update(
            {
                "종목코드": st.column_config.TextColumn("종목코드", pinned=True),
                "고유번호": st.column_config.TextColumn("고유번호", pinned=True),
                "기업명": st.column_config.TextColumn("기업명", pinned=True),
                "시장": st.column_config.TextColumn("시장"),
                "GICS 섹터": st.column_config.TextColumn("GICS 섹터"),
                "섹터": st.column_config.TextColumn("섹터"),
                "KSIC 대분류": st.column_config.TextColumn("KSIC 대분류"),
            }
        )
    config.update(
        {
            "종합점수": st.column_config.ProgressColumn(
                "종합점수",
                help=METRIC_HELP["종합점수"],
                min_value=0,
                max_value=100,
                format="%.1f점",
            ),
            "등급": st.column_config.TextColumn("등급", help=METRIC_HELP["등급"]),
            "판정": st.column_config.TextColumn("판정", help=METRIC_HELP["판정"]),
            "F-Score": st.column_config.ProgressColumn(
                "F-Score",
                help=METRIC_HELP["F-Score"],
                min_value=0,
                max_value=9,
                format="%d점",
            ),
            "현재가": st.column_config.NumberColumn("현재가", format="%,d원", help=METRIC_HELP["현재가"]),
            "시총(억원)": st.column_config.NumberColumn("시총(억원)", format="%,.1f억", help=METRIC_HELP["시총(억원)"]),
            "PER": st.column_config.NumberColumn("PER", format="%.2f배", help=METRIC_HELP["PER"]),
            "PBR": st.column_config.NumberColumn("PBR", format="%.2f배", help=METRIC_HELP["PBR"]),
            "P/CF": st.column_config.NumberColumn("P/CF", format="%.2f배", help=METRIC_HELP["P/CF"]),
            "EV/EBITDA": st.column_config.NumberColumn("EV/EBITDA", format="%.2f배", help=METRIC_HELP["EV/EBITDA"]),
            "RIM적정주가": st.column_config.NumberColumn("RIM적정주가", format="%,d원", help=METRIC_HELP["RIM적정주가"]),
            "안전마진(%)": st.column_config.NumberColumn("안전마진(%)", format="%.1f%%", help=METRIC_HELP["안전마진(%)"]),
            "20일일평균거래대금(억)": st.column_config.NumberColumn(
                "20일일평균거래대금(억)", format="%,.1f억", help=METRIC_HELP["거래대금"]
            ),
            "거래대금(억)": st.column_config.NumberColumn("거래대금(억)", format="%,.1f억", help=METRIC_HELP["거래대금"]),
            "외인순매수20일(억)": st.column_config.NumberColumn("외인순매수20일(억)", format="%,.1f억", help=METRIC_HELP["외인수급"]),
            "외인20일(억)": st.column_config.NumberColumn("외인20일(억)", format="%,.1f억", help=METRIC_HELP["외인수급"]),
            "기관순매수20일(억)": st.column_config.NumberColumn("기관순매수20일(억)", format="%,.1f억", help=METRIC_HELP["기관수급"]),
            "기관20일(억)": st.column_config.NumberColumn("기관20일(억)", format="%,.1f억", help=METRIC_HELP["기관수급"]),
            "매출성장률(%)": st.column_config.NumberColumn("매출성장률(%)", format="%.1f%%", help=METRIC_HELP["매출성장률(%)"]),
            "영업이익률(%)": st.column_config.NumberColumn("영업이익률(%)", format="%.1f%%", help=METRIC_HELP["영업이익률(%)"]),
            "ROE(%)": st.column_config.NumberColumn("ROE(%)", format="%.1f%%", help=METRIC_HELP["ROE(%)"]),
            "GP/A(%)": st.column_config.NumberColumn("GP/A(%)", format="%.1f%%", help=METRIC_HELP["GP/A(%)"]),
            "RMW(%)": st.column_config.NumberColumn("RMW(%)", format="%.1f%%", help=METRIC_HELP["RMW(%)"]),
            "부채비율(%)": st.column_config.NumberColumn("부채비율(%)", format="%.1f%%", help=METRIC_HELP["부채비율(%)"]),
            "유동비율(%)": st.column_config.NumberColumn("유동비율(%)", format="%.1f%%", help=METRIC_HELP["유동비율(%)"]),
            "총자산증가율_CMA(%)": st.column_config.NumberColumn(
                "총자산증가율_CMA(%)", format="%.1f%%", help=METRIC_HELP["총자산증가율_CMA(%)"]
            ),
            "자산증가율(%)": st.column_config.NumberColumn("자산증가율(%)", format="%.1f%%", help=METRIC_HELP["총자산증가율_CMA(%)"]),
            "OCF(억원)": st.column_config.NumberColumn("OCF(억원)", format="%,.1f억", help=METRIC_HELP["OCF(억원)"]),
            "FCF(억원)": st.column_config.NumberColumn("FCF(억원)", format="%,.1f억", help=METRIC_HELP["FCF(억원)"]),
            "순현금(억원)": st.column_config.NumberColumn("순현금(억원)", format="%,.1f억", help=METRIC_HELP["순현금(억원)"]),
            "발생액비율(%)": st.column_config.NumberColumn("발생액비율(%)", format="%.1f%%", help=METRIC_HELP["발생액비율(%)"]),
            "재고자산증가율(%)": st.column_config.NumberColumn("재고자산증가율(%)", format="%.1f%%", help=METRIC_HELP["재고자산증가율(%)"]),
            "재고증가율(%)": st.column_config.NumberColumn("재고증가율(%)", format="%.1f%%", help=METRIC_HELP["재고자산증가율(%)"]),
            "선급금비중(%)": st.column_config.NumberColumn("선급금비중(%)", format="%.1f%%", help=METRIC_HELP["선급금비중(%)"]),
            "개발비자산화(%)": st.column_config.NumberColumn("개발비자산화(%)", format="%.1f%%", help=METRIC_HELP["개발비자산화(%)"]),
            "Cash_Runway(년)": st.column_config.TextColumn("Cash_Runway(년)", help=METRIC_HELP["Cash_Runway(년)"]),
            "법차손비율(%)": st.column_config.NumberColumn("법차손비율(%)", format="%.1f%%", help=METRIC_HELP["법차손비율(%)"]),
            "매출30억요건": st.column_config.TextColumn("매출30억요건", help=METRIC_HELP["매출30억요건"]),
            "경고신호": st.column_config.TextColumn("경고신호", width="medium", help=METRIC_HELP["경고신호"]),
        }
    )
    return config


def _inject_fintech_theme_css() -> None:
    """모던 핀테크 SaaS 스타일 커스텀 CSS를 주입한다."""
    st.markdown(
        """
        <style>
        @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');
        @import url('https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css');

        /* 전체 메인 배경 & 기본 텍스트 */
        .stApp {
            background-color: #F8FAFC;
            color: #0F172A;
        }
        [data-testid="stHeader"] {
            background-color: rgba(248, 250, 252, 0.85);
            backdrop-filter: blur(8px);
        }

        /* 메인 타이틀 & 서브텍스트 (모던 프라이빗 뱅킹 스타일) */
        .app-hero {
            margin-bottom: 1.35rem;
            padding-top: 0.15rem;
            font-family: 'Inter', 'Pretendard Variable', 'Pretendard', -apple-system, BlinkMacSystemFont, sans-serif;
        }
        .app-hero-title {
            margin: 0;
            font-family: 'Inter', 'Pretendard Variable', 'Pretendard', -apple-system, BlinkMacSystemFont, sans-serif;
            font-size: 2.1rem;
            font-weight: 800;
            letter-spacing: -0.03em;
            line-height: 1.25;
        }
        .app-hero-brand {
            color: #2563EB;
        }
        .app-hero-grad {
            background: linear-gradient(90deg, #0F172A 0%, #1E3A8A 100%);
            -webkit-background-clip: text;
            background-clip: text;
            color: transparent;
            -webkit-text-fill-color: transparent;
            padding-right: 0.04em;
        }
        .app-hero-subtitle {
            margin: 0.4rem 0 0.85rem 0;
            font-family: 'Inter', 'Pretendard Variable', 'Pretendard', -apple-system, BlinkMacSystemFont, sans-serif;
            font-size: 0.95rem;
            font-weight: 500;
            color: #64748B;
            letter-spacing: -0.01em;
        }
        .app-hero-divider {
            height: 2px;
            width: 100%;
            border-radius: 999px;
            background: linear-gradient(90deg, #0F172A 0%, #2563EB 45%, transparent 100%);
        }

        /* 왼쪽 다크 네이비 사이드바 */
        section[data-testid="stSidebar"] {
            background-color: #0F172A;
            border-right: 1px solid #1E293B;
        }
        section[data-testid="stSidebar"] [data-testid="stMarkdownContainer"],
        section[data-testid="stSidebar"] label,
        section[data-testid="stSidebar"] .stCaption,
        section[data-testid="stSidebar"] p,
        section[data-testid="stSidebar"] span {
            color: #F1F5F9;
        }
        section[data-testid="stSidebar"] h1,
        section[data-testid="stSidebar"] h2,
        section[data-testid="stSidebar"] h3 {
            color: #FFFFFF;
            font-weight: 700;
        }
        section[data-testid="stSidebar"] hr {
            border-color: #334155;
        }
        section[data-testid="stSidebar"] [data-baseweb="select"] > div,
        section[data-testid="stSidebar"] [data-baseweb="input"] > div {
            background-color: #1E293B;
            border-color: #334155;
            color: #F1F5F9;
        }
        section[data-testid="stSidebar"] input {
            color: #F1F5F9;
        }
        section[data-testid="stSidebar"] button[kind="secondary"] {
            background-color: #1E293B;
            color: #F1F5F9;
            border: 1px solid #334155;
        }
        section[data-testid="stSidebar"] button[kind="secondary"]:hover {
            background-color: #334155;
            border-color: #475569;
            color: #FFFFFF;
        }
        section[data-testid="stSidebar"] [data-testid="stTooltipIcon"] svg {
            stroke: #94A3B8;
            color: #94A3B8;
        }
        section[data-testid="stSidebar"] [data-testid="stTooltipIcon"]:hover svg {
            stroke: #F8FAFC;
            color: #F8FAFC;
        }

        /* 사이드바 상단 브랜드 로고 */
        .sidebar-brand {
            padding: 0.25rem 0 1rem 0;
            margin-bottom: 0.75rem;
            border-bottom: 1px solid #1E293B;
        }
        .sidebar-brand-title {
            font-size: 1.25rem;
            font-weight: 800;
            color: #FFFFFF;
            letter-spacing: -0.02em;
        }
        .sidebar-brand-sub {
            font-size: 0.76rem;
            color: #94A3B8;
            margin-top: 0.2rem;
            letter-spacing: 0.02em;
        }

        /* 사이드바 다크 네이비 거시·시장 신호등 미니 카드 */
        .sidebar-macro-box {
            background-color: #1E293B;
            border: 1px solid #334155;
            border-radius: 10px;
            padding: 10px 12px;
            margin: 0.35rem 0 0.5rem 0;
        }
        .sidebar-macro-row {
            display: flex;
            justify-content: space-between;
            align-items: center;
            padding: 4px 0;
            font-size: 0.81rem;
            border-bottom: 1px solid rgba(51, 65, 85, 0.55);
        }
        .sidebar-macro-row:last-child {
            border-bottom: none;
            padding-bottom: 0;
        }
        .sidebar-macro-label {
            color: #CBD5E1 !important;
            font-weight: 600;
        }
        .sidebar-macro-val {
            color: #F8FAFC !important;
            font-weight: 700;
            text-align: right;
        }
        .sidebar-macro-sub {
            color: #94A3B8 !important;
            font-size: 0.73rem;
            font-weight: 500;
            margin-left: 4px;
        }

        /* 포인트 컬러: 로열 블루(#2563EB) 주요 실행 버튼 */
        button[kind="primary"],
        button[data-testid="stBaseButton-primary"],
        button[data-testid="stBaseButton-primaryFormSubmit"] {
            background-color: #2563EB !important;
            border-color: #2563EB !important;
            color: #FFFFFF !important;
            font-weight: 600 !important;
            border-radius: 8px !important;
            box-shadow: 0 1px 2px rgba(37, 99, 235, 0.25);
        }
        button[kind="primary"]:hover,
        button[data-testid="stBaseButton-primary"]:hover,
        button[data-testid="stBaseButton-primaryFormSubmit"]:hover {
            background-color: #1D4ED8 !important;
            border-color: #1D4ED8 !important;
        }

        /* 가로형 언더라인 탭 스타일 */
        div[data-baseweb="tab-list"] {
            gap: 1.5rem;
            border-bottom: 2px solid #E2E8F0;
            background-color: transparent;
            padding-bottom: 0;
            margin-bottom: 1.1rem;
        }
        button[data-baseweb="tab"] {
            padding: 0.65rem 0.25rem 0.75rem 0.25rem;
            font-size: 0.98rem;
            font-weight: 600;
            color: #64748B;
            background-color: transparent !important;
            border-bottom: 3px solid transparent;
        }
        button[data-baseweb="tab"]:hover {
            color: #0F172A;
        }
        button[data-baseweb="tab"][aria-selected="true"] {
            color: #2563EB !important;
            font-weight: 700 !important;
            border-bottom: 3px solid #2563EB !important;
        }
        div[data-baseweb="tab-highlight"] {
            background-color: #2563EB !important;
            height: 3px !important;
        }

        /* 상단 화이트 KPI 요약 카드 */
        .kpi-card {
            background-color: #FFFFFF;
            border: 1px solid #E2E8F0;
            border-radius: 12px;
            padding: 18px 20px;
            box-shadow: 0 1px 3px rgba(15, 23, 42, 0.06), 0 1px 2px rgba(15, 23, 42, 0.04);
            transition: box-shadow 0.15s ease, transform 0.15s ease;
            height: 100%;
        }
        .kpi-card:hover {
            box-shadow: 0 4px 12px rgba(15, 23, 42, 0.08);
        }
        .kpi-label {
            font-size: 0.80rem;
            font-weight: 600;
            color: #64748B;
            margin-bottom: 0.45rem;
            letter-spacing: -0.01em;
        }
        .kpi-value {
            font-size: clamp(1.12rem, 1.5vw, 1.55rem);
            font-weight: 800;
            color: #0F172A;
            line-height: 1.25;
            letter-spacing: -0.02em;
            word-break: keep-all;
        }
        .kpi-section-label {
            font-size: 0.84rem;
            font-weight: 700;
            color: #334155;
            margin: 0.9rem 0 0.45rem 0.1rem;
            letter-spacing: -0.01em;
        }

        /* 탭 3 상단 종합점수·등급·판정 배너 카드 */
        .score-banner {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: space-between;
            gap: 1rem;
            background: linear-gradient(135deg, #FFFFFF 0%, #F8FAFC 100%);
            border: 1px solid #CBD5E1;
            border-left: 5px solid #2563EB;
            border-radius: 12px;
            padding: 16px 22px;
            margin: 0.6rem 0 0.9rem 0;
            box-shadow: 0 2px 6px rgba(15, 23, 42, 0.06);
        }
        .score-banner-main {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            gap: 0.85rem;
        }
        .score-banner-num {
            font-size: 1.75rem;
            font-weight: 800;
            color: #0F172A;
            letter-spacing: -0.03em;
        }
        .score-banner-denom {
            font-size: 0.95rem;
            font-weight: 600;
            color: #64748B;
            margin-left: 0.15rem;
        }
        .score-pill {
            display: inline-flex;
            align-items: center;
            padding: 0.3rem 0.75rem;
            border-radius: 999px;
            font-size: 0.88rem;
            font-weight: 700;
            letter-spacing: -0.01em;
        }
        .score-pill-s { background-color: #DBEAFE; color: #1D4ED8; }
        .score-pill-a { background-color: #D1FAE5; color: #065F46; }
        .score-pill-b { background-color: #FEF3C7; color: #92400E; }
        .score-pill-c { background-color: #FEE2E2; color: #991B1B; }
        .score-pill-pass { background-color: #ECFDF5; color: #047857; border: 1px solid #A7F3D0; }
        .score-pill-warn { background-color: #FFFBEB; color: #B45309; border: 1px solid #FDE68A; }
        .score-pill-fail { background-color: #FEF2F2; color: #B91C1C; border: 1px solid #FECACA; }
        .score-banner-sub {
            font-size: 0.82rem;
            color: #475569;
            font-weight: 500;
        }
        .kpi-value.accent {
            color: #2563EB;
        }
        .kpi-value.positive {
            color: #059669;
        }
        .kpi-value.negative {
            color: #DC2626;
        }
        .kpi-sub {
            font-size: 0.77rem;
            color: #64748B;
            margin-top: 0.45rem;
        }

        /* 네이티브 st.metric & bordered container 카드 톤 통일 */
        div[data-testid="stMetric"] {
            background-color: #FFFFFF;
            border: 1px solid #E2E8F0;
            border-radius: 12px;
            padding: 16px 18px;
            box-shadow: 0 1px 3px rgba(15, 23, 42, 0.06), 0 1px 2px rgba(15, 23, 42, 0.04);
            transition: box-shadow 0.15s ease;
            height: 100%;
        }
        div[data-testid="stMetric"]:hover {
            box-shadow: 0 4px 12px rgba(15, 23, 42, 0.08);
        }
        div[data-testid="stMetricLabel"] p {
            font-size: 0.80rem !important;
            font-weight: 600 !important;
            color: #64748B !important;
            letter-spacing: -0.01em;
        }
        div[data-testid="stMetricValue"] > div {
            font-size: clamp(1.06rem, 1.42vw, 1.46rem) !important;
            font-weight: 800 !important;
            color: #0F172A;
            letter-spacing: -0.02em;
            line-height: 1.25;
        }
        div[data-testid="stMetricDelta"] > div {
            font-size: 0.76rem !important;
            font-weight: 500 !important;
        }
        div[data-testid="stVerticalBlockBorderWrapper"] {
            background-color: #FFFFFF;
            border-radius: 12px;
            border-color: #E2E8F0;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _render_sidebar_macro_widget(macro_snapshot: dict) -> None:
    """왼쪽 다크 네이비 사이드바에 거시·시장 신호등 미니 섹션을 표시한다."""
    markets = macro_snapshot.get("markets") or []
    macro = macro_snapshot.get("macro") or {}

    market_rows_html: list[str] = []
    for m in markets:
        name = html_lib.escape(str(m.get("name") or "-"))
        short_st = html_lib.escape(str(m.get("short_status") or "⚪ 미조회"))
        diff_pct = m.get("diff_pct")
        diff_html = (
            f'<span class="sidebar-macro-sub">({diff_pct:+.1f}%)</span>'
            if diff_pct is not None
            else ""
        )
        market_rows_html.append(
            f'<div class="sidebar-macro-row">'
            f'<span class="sidebar-macro-label">{name}</span>'
            f'<span class="sidebar-macro-val">{short_st}{diff_html}</span>'
            f"</div>"
        )

    fx = macro.get("usd_krw") or {}
    tnx = macro.get("us10y") or {}
    wti = macro.get("wti") or {}

    fx_val = f"{fx['price']:,.1f}원" if fx.get("price") is not None else "N/A"
    fx_chg = f"({fx['chg_1d_pct']:+.2f}%)" if fx.get("chg_1d_pct") is not None else ""

    tnx_val = f"{tnx['price']:.2f}%" if tnx.get("price") is not None else "N/A"
    tnx_chg = f"({tnx['chg_1d']:+.2f}%p)" if tnx.get("chg_1d") is not None else ""

    wti_val = f"${wti['price']:.2f}" if wti.get("price") is not None else "N/A"
    wti_chg = f"({wti['chg_1d_pct']:+.2f}%)" if wti.get("chg_1d_pct") is not None else ""

    macro_rows_html = [
        f'<div class="sidebar-macro-row"><span class="sidebar-macro-label">원/달러</span>'
        f'<span class="sidebar-macro-val">{html_lib.escape(fx_val)}<span class="sidebar-macro-sub">{html_lib.escape(fx_chg)}</span></span></div>',
        f'<div class="sidebar-macro-row"><span class="sidebar-macro-label">미국채 10Y</span>'
        f'<span class="sidebar-macro-val">{html_lib.escape(tnx_val)}<span class="sidebar-macro-sub">{html_lib.escape(tnx_chg)}</span></span></div>',
        f'<div class="sidebar-macro-row"><span class="sidebar-macro-label">WTI 유가</span>'
        f'<span class="sidebar-macro-val">{html_lib.escape(wti_val)}<span class="sidebar-macro-sub">{html_lib.escape(wti_chg)}</span></span></div>',
    ]

    st.subheader("🌐 거시·시장 신호등")
    st.markdown(
        f'<div class="sidebar-macro-box">{"".join(market_rows_html)}</div>'
        f'<div class="sidebar-macro-box">{"".join(macro_rows_html)}</div>',
        unsafe_allow_html=True,
    )
    updated_at = macro_snapshot.get("updated_at") or "-"
    st.caption(f"월봉 10MA 기준 · 갱신: {updated_at} (1시간 캐시)")


def _render_macro_expander(macro_snapshot: dict) -> None:
    """탭 1 상단에 접었다 펼 수 있는 거시 환경 요약(모듈 H) 익스팬더를 렌더링한다."""
    markets = macro_snapshot.get("markets") or []
    macro = macro_snapshot.get("macro") or {}
    insights = macro_snapshot.get("insights") or []

    # 1줄 헤더 요약 생성
    mkt_badges = []
    for m in markets:
        dot = "🟢" if m.get("is_bullish") is True else ("🔴" if m.get("is_bullish") is False else "⚪")
        mkt_badges.append(f"{m.get('name', '-')} {dot}")
    fx_px = (macro.get("usd_krw") or {}).get("price")
    tnx_px = (macro.get("us10y") or {}).get("price")
    wti_px = (macro.get("wti") or {}).get("price")

    quick_parts = []
    if fx_px is not None:
        quick_parts.append(f"원/달러 {fx_px:,.1f}원")
    if tnx_px is not None:
        quick_parts.append(f"미10Y {tnx_px:.2f}%")
    if wti_px is not None:
        quick_parts.append(f"WTI ${wti_px:.1f}")

    header_summary = " · ".join(mkt_badges)
    if quick_parts:
        header_summary = f"{header_summary}  |  {' · '.join(quick_parts)}"
    exp_title = f"🌐 거시 환경 요약 (모듈 H) — {header_summary}" if header_summary else "🌐 거시 환경 요약 (모듈 H)"

    with st.expander(exp_title, expanded=False):
        st.markdown('<div class="kpi-section-label">시장 신호등 (월봉 종가 vs 10개월 이동평균선)</div>', unsafe_allow_html=True)
        m_cols = st.columns(3)
        for col, m in zip(m_cols, markets):
            with col:
                close_v = m.get("close")
                ma10_v = m.get("ma10")
                diff_v = m.get("diff_pct")
                c1d = m.get("chg_1d_pct")
                c20d = m.get("chg_20d_pct")
                val_text = f"{close_v:,.2f}" if close_v is not None else "N/A"
                sub_parts = []
                if ma10_v is not None and diff_v is not None:
                    sub_parts.append(f"10MA {ma10_v:,.1f} ({diff_v:+.1f}%)")
                if c1d is not None:
                    sub_parts.append(f"전일 {c1d:+.2f}%")
                if c20d is not None:
                    sub_parts.append(f"20일 {c20d:+.1f}%")
                tone = "positive" if m.get("is_bullish") is True else ("negative" if m.get("is_bullish") is False else "default")
                _render_kpi_card(
                    f"{m.get('name', '-')} ({m.get('symbol', '')}) · {m.get('status', '⚪ 조회 불가')}",
                    val_text,
                    " · ".join(sub_parts) if sub_parts else "데이터 조회 불가",
                    tone=tone,
                    help_text=METRIC_HELP["시장신호등"],
                )

        st.markdown('<div class="kpi-section-label">핵심 거시 변수 (환율 · 금리 · 유가)</div>', unsafe_allow_html=True)
        g_cols = st.columns(3)
        fx = macro.get("usd_krw") or {}
        tnx = macro.get("us10y") or {}
        wti = macro.get("wti") or {}

        with g_cols[0]:
            fx_str = f"{fx['price']:,.1f}원" if fx.get("price") is not None else "N/A"
            fx_sub = " · ".join(
                p
                for p in (
                    f"전일 {fx['chg_1d_pct']:+.2f}%" if fx.get("chg_1d_pct") is not None else "",
                    f"20일 {fx['chg_20d_pct']:+.2f}%" if fx.get("chg_20d_pct") is not None else "",
                )
                if p
            ) or "조회 불가"
            _render_kpi_card("원/달러 환율 (KRW=X)", fx_str, fx_sub, help_text=METRIC_HELP["원달러"])

        with g_cols[1]:
            tnx_str = f"{tnx['price']:.2f}%" if tnx.get("price") is not None else "N/A"
            tnx_sub = " · ".join(
                p
                for p in (
                    f"전일 {tnx['chg_1d']:+.2f}%p" if tnx.get("chg_1d") is not None else "",
                    f"20일 {tnx['chg_20d']:+.2f}%p" if tnx.get("chg_20d") is not None else "",
                )
                if p
            ) or "조회 불가"
            _render_kpi_card("미국채 10년물 금리 (^TNX)", tnx_str, tnx_sub, help_text=METRIC_HELP["미국채10Y"])

        with g_cols[2]:
            wti_str = f"${wti['price']:.2f}" if wti.get("price") is not None else "N/A"
            wti_sub = " · ".join(
                p
                for p in (
                    f"전일 {wti['chg_1d_pct']:+.2f}%" if wti.get("chg_1d_pct") is not None else "",
                    f"20일 {wti['chg_20d_pct']:+.2f}%" if wti.get("chg_20d_pct") is not None else "",
                )
                if p
            ) or "조회 불가"
            _render_kpi_card("WTI 유가 (CL=F)", wti_str, wti_sub, help_text=METRIC_HELP["WTI"])

        if insights:
            st.markdown('<div class="kpi-section-label">투자 환경 해석 코멘트</div>', unsafe_allow_html=True)
            for line in insights:
                st.markdown(f"- {line}")


def _render_kpi_card(
    label: str,
    value: str,
    subtext: str = "",
    tone: str = "default",
    help_text: str | None = None,
) -> None:
    """모던 핀테크 스타일의 화이트 KPI 카드를 네이티브 st.metric(..., help=...)로 렌더링한다."""
    delta_color = {
        "accent": "blue",
        "positive": "green",
        "negative": "red",
    }.get(tone, "off")
    st.metric(
        label=str(label),
        value=str(value),
        delta=str(subtext) if subtext else None,
        delta_color=delta_color,
        delta_arrow="off",
        help=help_text,
        border=True,
    )


def _render_score_banner(score_info: dict, is_listed: bool = True) -> None:
    """탭 3 종목 카드 상단에 종합점수(100점 만점) | 등급 | 판정 배너 카드를 표시한다."""
    score = score_info["종합점수"]
    grade = score_info["등급"]
    verdict = score_info["판정"]
    bd = score_info.get("_score_breakdown") or {}

    grade_cls = {
        "S등급": "score-pill-s",
        "A등급": "score-pill-a",
        "B등급": "score-pill-b",
        "C등급": "score-pill-c",
    }.get(grade, "score-pill-c")

    if "통과" in verdict:
        verdict_cls = "score-pill-pass"
    elif "주의" in verdict:
        verdict_cls = "score-pill-warn"
    else:
        verdict_cls = "score-pill-fail"

    if is_listed:
        sub_text = (
            f"퀄리티·수익성 {bd.get('퀄리티·수익성', 0):.1f}/40 · "
            f"재무안정성 {bd.get('재무안정성', 0):.1f}/25 · "
            f"밸류에이션 {bd.get('밸류에이션', 0):.1f}/25 · "
            f"유동성·수급 {bd.get('유동성·수급', 0):.1f}/10"
        )
    else:
        sub_text = (
            f"퀄리티·수익성 {bd.get('퀄리티·수익성', 0):.1f}/40 · "
            f"재무안정성 {bd.get('재무안정성', 0):.1f}/25 (비상장 65점→100점 환산)"
        )

    safe_score_tip = html_lib.escape(METRIC_HELP["종합점수"], quote=True)
    st.markdown(
        f"""
        <div class="score-banner" title="{safe_score_tip}">
            <div class="score-banner-main">
                <div>
                    <span class="score-banner-num">{score:.1f}점</span>
                    <span class="score-banner-denom">/ 100점</span>
                </div>
                <span class="score-pill {grade_cls}">{html_lib.escape(grade)}</span>
                <span class="score-pill {verdict_cls}">{html_lib.escape(verdict)}</span>
            </div>
            <div class="score-banner-sub">{html_lib.escape(sub_text)}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _render_summary_kpi_row(
    top_df: pd.DataFrame,
    raw_df: pd.DataFrame,
    scanned_count: int,
    filtered_count: int,
    is_unlisted: bool = False,
) -> None:
    """탭 1·탭 2 결과 표 상단에 4개의 화이트 KPI 요약 카드를 가로 배치한다."""
    metric_df = top_df if not top_df.empty else raw_df

    # 1) S/A등급 우량 후보 수
    sa_cnt = (
        int(raw_df["등급"].isin(["S등급", "A등급"]).sum())
        if (not raw_df.empty and "등급" in raw_df.columns)
        else 0
    )
    pass_cnt = (
        int((raw_df["판정"] == "✅ 통과").sum())
        if (not raw_df.empty and "판정" in raw_df.columns)
        else 0
    )

    # 2) 평균 F-Score (및 평균 종합점수 보조)
    valid_f = (
        pd.to_numeric(metric_df["F-Score"], errors="coerce").dropna()
        if (not metric_df.empty and "F-Score" in metric_df.columns)
        else pd.Series(dtype="float")
    )
    avg_f_text = f"{valid_f.mean():.1f} / 9점" if not valid_f.empty else "N/A"
    valid_total = (
        pd.to_numeric(metric_df["종합점수"], errors="coerce").dropna()
        if (not metric_df.empty and "종합점수" in metric_df.columns)
        else pd.Series(dtype="float")
    )
    avg_total_sub = f"평균 종합점수 {valid_total.mean():.1f}점" if not valid_total.empty else "평가 데이터 없음"

    # 3) 평균 GP/A
    valid_gpa = (
        pd.to_numeric(metric_df["GP/A(%)"], errors="coerce").dropna()
        if (not metric_df.empty and "GP/A(%)" in metric_df.columns)
        else pd.Series(dtype="float")
    )
    avg_gpa_text = f"{valid_gpa.mean():.1f}%" if not valid_gpa.empty else "N/A"

    # 4) 평균 안전마진 (값이 있을 때만 평균 계산)
    valid_mos = (
        pd.to_numeric(metric_df["안전마진(%)"], errors="coerce").dropna()
        if (not metric_df.empty and "안전마진(%)" in metric_df.columns)
        else pd.Series(dtype="float")
    )
    if not valid_mos.empty:
        mos_mean = float(valid_mos.mean())
        avg_mos_text = f"{mos_mean:+.1f}%"
        mos_tone = "positive" if mos_mean > 0 else ("negative" if mos_mean < 0 else "default")
        mos_sub = f"RIM 산출 {len(valid_mos):,}개 기업 평균"
    else:
        avg_mos_text = "N/A"
        mos_tone = "default"
        mos_sub = "비상장 (주가 미적용)" if is_unlisted else "안전마진 데이터 없음"

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        _render_kpi_card(
            "S/A등급 우량 후보",
            f"{sa_cnt:,}개",
            f"최종 통과 {pass_cnt:,}개 · 스캔 {scanned_count:,}개 (표시 {filtered_count:,}개)",
            tone="accent",
            help_text=METRIC_HELP["종합점수"],
        )
    with c2:
        _render_kpi_card(
            "평균 F-Score",
            avg_f_text,
            avg_total_sub,
            help_text=METRIC_HELP["F-Score"],
        )
    with c3:
        _render_kpi_card(
            "평균 GP/A",
            avg_gpa_text,
            f"총자산 이익률 ({len(valid_gpa):,}개)",
            help_text=METRIC_HELP["GP/A(%)"],
        )
    with c4:
        _render_kpi_card(
            "평균 안전마진",
            avg_mos_text,
            mos_sub,
            tone=mos_tone,
            help_text=METRIC_HELP["안전마진(%)"],
        )
    st.space("small")


def _select_view_columns(
    df: pd.DataFrame,
    view_mode: str,
    is_unlisted: bool = False,
) -> pd.DataFrame:
    """선택한 뷰 모드에 맞춰 좌우 스크롤을 최소화한 컬럼 부분집합과 짧은 표시명을 반환한다."""
    if df.empty:
        return df

    id_cols = ["고유번호", "기업명"] if is_unlisted else ["종목코드", "기업명"]
    sector_col = "KSIC 대분류" if is_unlisted else "섹터"

    if view_mode == "핵심 요약":
        if is_unlisted:
            wanted = id_cols + [
                "종합점수",
                "등급",
                "판정",
                sector_col,
                "F-Score",
                "GP/A(%)",
                "ROE(%)",
                "순현금(억원)",
                "경고신호",
            ]
        else:
            wanted = id_cols + [
                "종합점수",
                "등급",
                "판정",
                sector_col,
                "F-Score",
                "GP/A(%)",
                "ROE(%)",
                "순현금(억원)",
                "안전마진(%)",
                "경고신호",
            ]
    elif view_mode == "수익·리스크(A·B)":
        wanted = id_cols + [
            "매출성장률(%)",
            "영업이익률(%)",
            "FCF(억원)",
            "RMW(%)",
            "부채비율(%)",
            "유동비율(%)",
            "발생액비율(%)",
            "경고신호",
        ]
    elif view_mode == "밸류·수급(D·I)":
        wanted = id_cols + [
            "현재가",
            "시총(억원)",
            "PER",
            "PBR",
            "P/CF",
            "EV/EBITDA",
            "RIM적정주가",
            "안전마진(%)",
            "20일일평균거래대금(억)",
            "외인순매수20일(억)",
            "기관순매수20일(억)",
        ]
    elif view_mode == "바이오 특화(C)":
        wanted = id_cols + [
            sector_col,
            "F-Score",
            "개발비자산화(%)",
            "Cash_Runway(년)",
            "법차손비율(%)",
            "매출30억요건",
            "순현금(억원)",
            "경고신호",
        ]
    else:
        wanted = list(df.columns)

    existing = [c for c in wanted if c in df.columns]
    view_df = df[existing].copy()
    rename_map = {k: v for k, v in DISPLAY_COL_RENAME.items() if k in view_df.columns}
    if rename_map:
        view_df = view_df.rename(columns=rename_map)
    return view_df


def _style_results_table(df: pd.DataFrame):
    """
    표시용 DataFrame의 등급·판정·경고신호에 시각적 배지와
    은은한 색상 스타일을 적용한다. (원본 DataFrame 및 CSV 데이터는 변경하지 않음)
    """
    disp = df.copy()
    if "경고신호" in disp.columns:
        def _badge_text(val) -> str:
            text = str(val or "").strip()
            if not text or text == "양호":
                return "🟢 양호"
            return f"⚠️ {text}"

        disp["경고신호"] = disp["경고신호"].map(_badge_text)

    styler = disp.style

    if "등급" in disp.columns:
        def _grade_style(val) -> str:
            t = str(val or "")
            if t == "S등급":
                return "background-color: #DBEAFE; color: #1D4ED8; font-weight: 700;"
            if t == "A등급":
                return "background-color: #D1FAE5; color: #065F46; font-weight: 700;"
            if t == "B등급":
                return "background-color: #FEF3C7; color: #92400E; font-weight: 600;"
            if t == "C등급":
                return "background-color: #FEE2E2; color: #991B1B; font-weight: 600;"
            return ""

        styler = styler.map(_grade_style, subset=["등급"])

    if "판정" in disp.columns:
        def _verdict_style(val) -> str:
            t = str(val or "")
            if "통과" in t:
                return "background-color: #ECFDF5; color: #047857; font-weight: 700;"
            if "주의" in t:
                return "background-color: #FFFBEB; color: #B45309; font-weight: 600;"
            if "탈락" in t:
                return "background-color: #FEF2F2; color: #B91C1C; font-weight: 700;"
            return ""

        styler = styler.map(_verdict_style, subset=["판정"])

    if "경고신호" in disp.columns:
        def _flag_cell_style(val) -> str:
            text = str(val or "")
            if text.startswith("🟢"):
                return "background-color: #ECFDF5; color: #065F46; font-weight: 600;"
            if text.startswith("⚠️"):
                return "background-color: #FEF2F2; color: #991B1B; font-weight: 600;"
            return ""

        styler = styler.map(_flag_cell_style, subset=["경고신호"])

    return styler


def _safe_filename_part(text: str) -> str:
    cleaned = re.sub(r"[^\w가-힣-]+", "_", text.strip())
    return cleaned.strip("_") or "all"


def export_passed_stocks_json(
    df: pd.DataFrame,
    merge_existing: bool = True,
    out_path: str = PASSED_STOCKS_PATH,
) -> dict:
    """
    현재 필터링된 상장사 결과 중 S/A등급 종목의 핵심 정보를
    stock-screen 연동용 JSON 파일(data/passed_stocks.json)로 저장한다.
    """
    if df.empty or "종목코드" not in df.columns or "등급" not in df.columns:
        return {"path": os.path.abspath(out_path), "exported_count": 0, "total_saved": 0}

    sa_df = df[
        df["등급"].isin(["S등급", "A등급"])
        & (df["종목코드"].fillna("").astype(str).str.strip() != "")
    ]
    if sa_df.empty:
        return {"path": os.path.abspath(out_path), "exported_count": 0, "total_saved": 0}

    today_str = datetime.now().strftime("%Y-%m-%d")
    new_records: list[dict] = []
    for _, row in sa_df.iterrows():
        stock_code = str(row.get("종목코드", "")).strip().zfill(6)
        if not stock_code:
            continue
        sector_val = row.get("GICS 섹터")
        if pd.isna(sector_val) or not str(sector_val).strip():
            sector_val = row.get("섹터", DEFAULT_SECTOR)
        total_score = row.get("종합점수")
        rim_price = row.get("RIM적정주가")
        mos = row.get("안전마진(%)")

        new_records.append(
            {
                "stock_code": stock_code,
                "corp_name": str(row.get("기업명", "")).strip(),
                "sector": str(sector_val or DEFAULT_SECTOR).strip(),
                "total_score": round(float(total_score), 1) if pd.notna(total_score) else None,
                "grade": str(row.get("등급", "")).strip(),
                "rim_price": int(round(float(rim_price))) if pd.notna(rim_price) else None,
                "margin_of_safety": round(float(mos), 1) if pd.notna(mos) else None,
                "updated_at": today_str,
            }
        )

    final_map: dict[str, dict] = {}
    if merge_existing and os.path.exists(out_path):
        try:
            with open(out_path, "r", encoding="utf-8") as f:
                existing = json.load(f)
            if isinstance(existing, list):
                for item in existing:
                    if isinstance(item, dict) and item.get("stock_code"):
                        code = str(item["stock_code"]).strip().zfill(6)
                        final_map[code] = item
        except (OSError, json.JSONDecodeError):
            pass

    for rec in new_records:
        final_map[rec["stock_code"]] = rec

    final_records = sorted(
        final_map.values(),
        key=lambda x: (x.get("total_score") is not None, x.get("total_score") or -1.0),
        reverse=True,
    )

    parent = os.path.dirname(out_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(final_records, f, ensure_ascii=False, indent=2)

    return {
        "path": os.path.abspath(out_path),
        "exported_count": len(new_records),
        "total_saved": len(final_records),
    }


def _render_ai_report_box(ai_res: dict) -> None:
    """AI 공시·주석 요약 결과 또는 안전 안내 메시지를 표시한다."""
    if ai_res.get("status") == "ok" and ai_res.get("summary"):
        src_label = "로컬 SQLite 캐시" if ai_res.get("from_cache") else "Gemini API 신규 생성"
        meta_parts = [
            f"모델: `{ai_res.get('model_name', 'gemini-2.5-flash')}`",
            f"출처: {src_label}",
        ]
        if ai_res.get("is_bio"):
            meta_parts.append("🧬 바이오 특화 항목(5번) 포함")
        if ai_res.get("rcept_no"):
            meta_parts.append(f"보고서 접수번호: `{ai_res['rcept_no']}`")
        if ai_res.get("updated_at"):
            meta_parts.append(f"생성시각: {ai_res['updated_at']}")
        st.caption(" · ".join(meta_parts))
        st.markdown(ai_res["summary"])

        disclosures = ai_res.get("disclosures") or []
        if disclosures:
            with st.expander(f"참고한 최근 주요 공시 목록 ({len(disclosures)}건)"):
                disc_df = pd.DataFrame(disclosures)
                cols = [c for c in ("rcept_dt", "report_nm", "rcept_no") if c in disc_df.columns]
                if cols:
                    disc_df = disc_df[cols].rename(
                        columns={"rcept_dt": "접수일자", "report_nm": "공시제목", "rcept_no": "접수번호"}
                    )
                st.dataframe(disc_df, hide_index=True, alt="AI 요약에 참고한 최근 주요 공시 목록")
    else:
        st.warning(ai_res.get("message") or "AI 공시 요약을 생성하지 못했습니다.")


def _render_table_ai_panel(
    top_df: pd.DataFrame,
    year: str,
    enable_ai: bool,
    force_refresh: bool,
    key_prefix: str,
    stock_to_corp: dict[str, str] | None = None,
    is_unlisted: bool = False,
) -> None:
    """탭 1·탭 2 결과 표 하단에 '상위 통과 종목 선택 -> AI 공시 요약 실행' 패널을 표시한다."""
    if top_df.empty:
        return

    if not enable_ai:
        st.caption(
            "💡 사이드바에서 **'🤖 AI 공시 요약 활성화 (2-B 확장)'** 토글을 켜면 "
            "위 통과 종목 중 원하는 기업만 선택해 AI 공시·주석 1페이지 요약을 실행할 수 있습니다."
        )
        return

    options: list[dict] = []
    for row in top_df.itertuples():
        corp_name = getattr(row, "기업명", "")
        if is_unlisted:
            corp_code = str(getattr(row, "고유번호", "")).strip().zfill(8)
            label = f"{corp_name} ({corp_code})"
            gics_val = ""
            sector_val = getattr(row, "KSIC 대분류", "") if hasattr(row, "KSIC 대분류") else ""
        else:
            stock_code = str(getattr(row, "종목코드", "")).strip()
            corp_code = (stock_to_corp or {}).get(stock_code, "")
            if not corp_code:
                continue
            label = f"{corp_name} ({stock_code})"
            gics_val = getattr(row, "_4", "")  # fallback handled via index below
            sector_val = getattr(row, "섹터", "")
        options.append(
            {
                "label": label,
                "corp_code": corp_code,
                "corp_name": corp_name,
                "gics_sector": gics_val,
                "sector": sector_val,
            }
        )

    # GICS 섹터 컬럼명(공백 포함)을 안전하게 매핑
    if not is_unlisted and "GICS 섹터" in top_df.columns:
        gics_list = top_df["GICS 섹터"].tolist()
        for opt, g_val in zip(options, gics_list):
            opt["gics_sector"] = str(g_val or "")

    if not options:
        return

    with st.container(border=True):
        st.subheader("🤖 상위 통과 종목 선택 → AI 공시 요약 실행")
        col_sel, col_run, col_ref = st.columns([3, 1.2, 1.0], vertical_alignment="bottom")
        labels = [o["label"] for o in options]
        with col_sel:
            chosen_label = st.selectbox(
                "AI 공시·주석 요약을 실행할 기업 선택",
                options=labels,
                index=0,
                key=f"{key_prefix}_ai_select",
            )
        chosen = next(o for o in options if o["label"] == chosen_label)
        with col_run:
            run_ai = st.button(
                "🤖 AI 공시 요약 실행",
                type="primary",
                width="stretch",
                key=f"{key_prefix}_ai_run_btn",
            )
        with col_ref:
            refresh_ai = st.button(
                "🔄 새로 요약",
                width="stretch",
                key=f"{key_prefix}_ai_refresh_btn",
            )

        cache_key = (chosen["corp_code"], str(year))
        if run_ai or refresh_ai:
            target_is_bio = is_bio_company(
                corp_name=chosen["corp_name"],
                gics_sector=chosen["gics_sector"],
                sector=chosen["sector"],
            )
            with st.spinner(f"{chosen['corp_name']}의 최근 공시·사업보고서 주석을 Gemini로 분석 중..."):
                ai_res = analyze_disclosures(
                    corp_code=chosen["corp_code"],
                    corp_name=chosen["corp_name"],
                    bsns_year=year,
                    is_bio=target_is_bio,
                    force_refresh=(force_refresh or refresh_ai),
                )
            st.session_state["ai_summary_cache"][cache_key] = ai_res

        shown_res = st.session_state["ai_summary_cache"].get(cache_key)
        if shown_res is None:
            db_cached = get_cached_ai_summary(chosen["corp_code"], year)
            if db_cached is not None:
                shown_res = {"status": "ok", "from_cache": True, **db_cached}
        if shown_res is not None:
            _render_ai_report_box(shown_res)


def _scan_listed_targets(
    target_df: pd.DataFrame,
    year: str,
    force_refresh: bool,
    required_return: float,
    scope_label: str,
    scan_mode: str,
    include_bio: bool = False,
) -> dict:
    """상장사 타겟 목록을 스캔해 재무·밸류에이션·수급 지표(및 헬스케어 시 바이오 특화 지표)를 수집한다."""
    results = []
    cache_hits = 0
    skipped_count = 0
    progress = st.progress(0)
    status_slot = st.empty()

    for idx, row in enumerate(target_df.itertuples(), start=1):
        status_slot.caption(f"스캔 중 ({idx}/{len(target_df)}): {row.corp_name} ({row.stock_code})")
        if include_bio:
            df_cfs, df_ofs, from_cache = fetch_financials_pair(
                row.corp_code,
                bsns_year=year,
                force_refresh=force_refresh,
            )
            if not df_cfs.empty:
                df_fs, fs_type = df_cfs, "연결(CFS)"
            elif not df_ofs.empty:
                df_fs, fs_type = df_ofs, "별도(OFS)"
            else:
                df_fs, fs_type = pd.DataFrame(), ""
        else:
            df_cfs, df_ofs = pd.DataFrame(), pd.DataFrame()
            df_fs, fs_type, from_cache = fetch_financials_with_fallback(
                row.corp_code,
                bsns_year=year,
                force_refresh=force_refresh,
            )
        if from_cache:
            cache_hits += 1

        basic_metrics = calculate_basic_metrics(df_fs)
        if basic_metrics:
            market_info = fetch_market_snapshot(row.stock_code, force_refresh=force_refresh)
            val_metrics = calculate_valuation_metrics(
                df_fs,
                market_info,
                required_return=required_return,
            )
            bio_cols: dict = {}
            bio_metrics_obj = None
            merged_flag = basic_metrics["경고신호"]
            if include_bio:
                bio_metrics_obj = calculate_bio_metrics(df_cfs, df_ofs)
                bio_cols = {
                    "개발비자산화(%)": bio_metrics_obj["개발비자산화(%)"],
                    "Cash_Runway(년)": _fmt_runway_cell(bio_metrics_obj["Cash_Runway(년)"]),
                    "법차손비율(%)": bio_metrics_obj["법차손비율(%)"],
                    "매출30억요건": bio_metrics_obj["매출30억요건"],
                }
                merged_flag = _merge_red_flags(merged_flag, bio_metrics_obj["_bio_flags_list"])

            score_res = calculate_total_score(
                basic_metrics={**basic_metrics, "경고신호": merged_flag},
                valuation_metrics=val_metrics,
                bio_metrics=bio_metrics_obj,
                is_listed=True,
            )

            basic_rest = {
                k: v
                for k, v in basic_metrics.items()
                if k not in ("F-Score", "F-Score(평가항목)", "경고신호")
            }
            results.append(
                {
                    "종목코드": row.stock_code,
                    "기업명": row.corp_name,
                    "종합점수": score_res["종합점수"],
                    "등급": score_res["등급"],
                    "판정": score_res["판정"],
                    "시장": getattr(row, "market", DEFAULT_MARKET),
                    "GICS 섹터": getattr(row, "gics_sector", DEFAULT_SECTOR),
                    "섹터": getattr(row, "sector", DEFAULT_SECTOR),
                    "재무제표": fs_type,
                    "F-Score": basic_metrics["F-Score"],
                    "F-Score(평가항목)": basic_metrics["F-Score(평가항목)"],
                    "현재가": val_metrics["현재가"],
                    "시총(억원)": val_metrics["시총(억원)"],
                    "PER": val_metrics["PER"],
                    "PBR": val_metrics["PBR"],
                    "P/CF": val_metrics["P/CF"],
                    "EV/EBITDA": val_metrics["EV/EBITDA"],
                    "RIM적정주가": val_metrics["RIM적정주가"],
                    "안전마진(%)": val_metrics["안전마진(%)"],
                    "20일일평균거래대금(억)": val_metrics["20일일평균거래대금(억)"],
                    "외인순매수20일(억)": val_metrics["외인순매수20일(억)"],
                    "기관순매수20일(억)": val_metrics["기관순매수20일(억)"],
                    **basic_rest,
                    **bio_cols,
                    "경고신호": merged_flag,
                    "_rim_equity": val_metrics["_rim_equity"],
                    "_rim_roe": val_metrics["_rim_roe"],
                    "_rim_shares": val_metrics["_rim_shares"],
                    "_rim_close": val_metrics["_rim_close"],
                }
            )
        else:
            skipped_count += 1

        progress.progress(idx / len(target_df))

    status_slot.empty()
    return {
        "raw_df": pd.DataFrame(results),
        "year": year,
        "scan_mode": scan_mode,
        "scope_label": scope_label,
        "scanned_count": len(target_df),
        "cache_hits": cache_hits,
        "skipped_count": skipped_count,
    }


def _render_grade_filter_bar(key_prefix: str) -> list[str]:
    """실행 버튼 상단에 S/A/B/C 등급별 개별 체크박스 필터를 가로 배치하고 선택된 등급 목록을 반환한다."""
    st.markdown('<div class="kpi-section-label">표시할 등급 선택</div>', unsafe_allow_html=True)
    grade_specs = [
        ("S등급", "S등급", "S"),
        ("A등급", "A등급", "A"),
        ("B등급", "B등급", "B"),
        ("C등급", "C등급", "C"),
    ]
    cols = st.columns(4)
    selected: list[str] = []
    for col, (grade_val, label, suffix) in zip(cols, grade_specs):
        with col:
            checked = st.checkbox(label, value=True, key=f"{key_prefix}_grade_{suffix}")
            if checked:
                selected.append(grade_val)
    return selected


def _render_listed_results(
    scan_state: dict,
    top_n: int,
    exclude_red_flags: bool,
    selected_grades: list[str],
    min_trading_value: float,
    sort_by: str,
    required_return: float,
    key_prefix: str,
    enable_ai: bool = False,
    force_refresh: bool = False,
    stock_to_corp: dict[str, str] | None = None,
) -> None:
    """상장사 스크리닝 결과 요약 카드, CSV 다운로드, 테이블을 공통 렌더링한다."""
    raw_df = scan_state["raw_df"]
    if raw_df.empty:
        st.warning(
            "조회된 재무 데이터가 없습니다. `.env`의 `DART_API_KEY`와 선택한 사업연도(및 API 호출 한도)를 확인해주세요."
        )
        return

    if not selected_grades:
        st.info("표시할 등급을 1개 이상 선택해 주세요.")
        return

    recalc_raw_df = _apply_rim_recalculation(raw_df, required_return=required_return)
    top_df, filtered_count = prepare_ranked_results(
        raw_df,
        top_n=top_n,
        exclude_red_flags=exclude_red_flags,
        selected_grades=selected_grades,
        min_trading_value=min_trading_value,
        sort_by=sort_by,
        required_return=required_return,
    )

    _render_summary_kpi_row(
        top_df=top_df,
        raw_df=recalc_raw_df,
        scanned_count=scan_state["scanned_count"],
        filtered_count=filtered_count,
        is_unlisted=False,
    )

    caption_parts = [
        f"DB 캐시 적중: {scan_state['cache_hits']}/{scan_state['scanned_count']}건",
        f"RIM 요구수익률 r={required_return:.1f}%",
    ]
    if min_trading_value > 0:
        caption_parts.append(f"최소 20일 일평균 거래대금 ≥ {min_trading_value:,.1f}억원")
    if scan_state["skipped_count"] > 0:
        caption_parts.append(
            f"{scan_state['year']}년 재무 미제출/비표준 {scan_state['skipped_count']}개 제외"
        )
    st.caption(" · ".join(caption_parts))

    if top_df.empty:
        st.info(
            "현재 필터(등급 / 경고신호 제외 / 최소 일평균 거래대금)를 만족하는 기업이 없습니다. 필터 조건을 완화해 보세요."
        )
        return

    header_col, dl_col, export_col = st.columns([2.2, 1.0, 1.4], vertical_alignment="bottom")
    with header_col:
        st.subheader(f"상위 {len(top_df)}개 기업 ({scan_state['scope_label']} · {sort_by})")
    with dl_col:
        slug = _safe_filename_part(scan_state["scope_label"])
        csv_bytes = top_df.to_csv(index=False).encode("utf-8-sig")
        st.download_button(
            label="📥 CSV 다운로드",
            data=csv_bytes,
            file_name=f"dart_{key_prefix}_{scan_state['year']}_{slug}_top{len(top_df)}.csv",
            mime="text/csv",
            width="stretch",
            key=f"{key_prefix}_download_csv",
        )
    with export_col:
        merge_existing = st.checkbox(
            "기존 목록에 중복 없이 추가",
            value=True,
            help="체크 시 기존 data/passed_stocks.json에 종목코드 기준으로 중복 없이 병합하고, 해제 시 새로 덮어씁니다.",
            key=f"{key_prefix}_export_merge",
        )
        export_json_btn = st.button(
            "📤 stock-screen으로 전달 (JSON 저장)",
            width="stretch",
            key=f"{key_prefix}_export_json_btn",
        )

    if export_json_btn:
        exp_res = export_passed_stocks_json(top_df, merge_existing=merge_existing)
        if exp_res["exported_count"] == 0:
            st.warning("현재 필터링된 결과에 저장할 S/A등급 상장사가 없습니다.")
        else:
            mode_text = "중복 없이 병합" if merge_existing else "새로 덮어쓰기"
            msg = (
                f"JSON 저장 완료 ({mode_text}): `{exp_res['path']}` "
                f"(이번 전달 **{exp_res['exported_count']}개** · 전체 저장 **{exp_res['total_saved']}개**)"
            )
            st.toast(f"stock-screen 전달 완료 ({exp_res['exported_count']}개 저장)", icon="📤")
            st.success(msg)

    has_bio_cols = any(col in top_df.columns for col in BIO_DISPLAY_COLS)
    view_options = ["핵심 요약", "수익·리스크(A·B)", "밸류·수급(D·I)"]
    if has_bio_cols:
        view_options.append("바이오 특화(C)")
    view_options.append("전체 보기")

    view_mode = st.radio(
        "표시 항목",
        options=view_options,
        index=0,
        horizontal=True,
        key=f"{key_prefix}_view_mode",
    )
    display_df = _select_view_columns(top_df, view_mode=view_mode, is_unlisted=False)

    st.dataframe(
        _style_results_table(display_df),
        hide_index=True,
        column_config=_build_metric_column_config(include_identity_cols=True),
        alt=f"{scan_state['scope_label']} 스크리닝 상위 기업 ({view_mode})",
    )
    _render_table_ai_panel(
        top_df=top_df,
        year=scan_state["year"],
        enable_ai=enable_ai,
        force_refresh=force_refresh,
        key_prefix=key_prefix,
        stock_to_corp=stock_to_corp,
        is_unlisted=False,
    )


def _render_company_overview_card(overview: dict | None, corp_name: str, corp_code: str) -> None:
    """재무제표가 없는 비상장 법인 등에 Open DART 기업개황(company.json) 기본 정보를 깔끔하게 표시한다."""
    ov = overview or {}
    detail = ov.get("detail") or {}
    ksic = ov.get("ksic_major") or UNCLASSIFIED_KSIC
    induty = ov.get("induty_code") or "-"

    ceo_nm = detail.get("ceo_nm") or "-"
    est_dt = detail.get("est_dt") or "-"
    corp_cls_label = detail.get("corp_cls_label") or "기타(비상장 법인)"
    acc_mt = detail.get("acc_mt") or "-"
    adres = detail.get("adres") or "-"
    hm_url = detail.get("hm_url") or "-"
    bizr_no = detail.get("bizr_no") or "-"

    st.markdown('<div class="kpi-section-label">🏢 기본 기업개황 (Open DART company.json)</div>', unsafe_allow_html=True)
    o1, o2, o3, o4 = st.columns(4)
    with o1:
        _render_kpi_card("대표자명", ceo_nm, corp_cls_label)
    with o2:
        _render_kpi_card("설립일", est_dt, f"결산월: {acc_mt}")
    with o3:
        _render_kpi_card("업종 (KSIC 대분류)", ksic, f"표준산업코드: {induty}")
    with o4:
        _render_kpi_card("고유번호 / 사업자번호", corp_code, f"사업자번호: {bizr_no}")

    info_lines = [f"- **소재지(주소):** {adres}"]
    if hm_url and hm_url != "-":
        info_lines.append(f"- **홈페이지:** {hm_url}")
    st.markdown("\n".join(info_lines))


def _render_unlisted_results(
    scan_state: dict,
    top_n: int,
    exclude_red_flags: bool,
    selected_grades: list[str],
    sort_by: str,
    key_prefix: str,
    enable_ai: bool = False,
    force_refresh: bool = False,
) -> None:
    """비상장사 스크리닝 결과(Open DART 재무 지표 전용)를 렌더링한다."""
    raw_df = scan_state["raw_df"]
    no_fs_rows = scan_state.get("no_fs_overviews") or []
    diag = scan_state.get("diagnostics") or {}

    if raw_df.empty:
        checked_n = int(diag.get("checked_candidates", scan_state.get("scanned_count", 0)))
        ksic_matched_n = int(diag.get("ksic_matched", 0))
        no_fs_n = int(diag.get("no_fs_count", scan_state.get("skipped_count", 0)))
        api_errors: list[str] = list(diag.get("api_errors") or [])
        has_api_err = len(api_errors) > 0

        st.warning(
            f"**{scan_state['scope_label']}** ({scan_state['year']}년) 조건에서 "
            "재무제표가 확인된 비상장사를 찾지 못했습니다. 아래 탐색 진단 내역을 확인해 주세요."
        )

        d1, d2, d3, d4 = st.columns(4)
        with d1:
            _render_kpi_card(
                "① 확인한 후보 수",
                f"{checked_n:,}개",
                f"최대 시도 한도 {diag.get('max_attempts', checked_n)}개",
            )
        with d2:
            _render_kpi_card(
                "② 업종코드(KSIC) 일치 수",
                f"{ksic_matched_n:,}개",
                "company.json induty_code 기준",
                tone="accent" if ksic_matched_n > 0 else "default",
            )
        with d3:
            _render_kpi_card(
                "③ 재무제표 미제출(비외감)",
                f"{no_fs_n:,}건",
                f"{scan_state['year']}년 CFS·OFS 모두 미등록",
                tone="negative" if no_fs_n > 0 else "default",
            )
        with d4:
            _render_kpi_card(
                "④ API 오류 여부",
                "⚠️ 오류 발생" if has_api_err else "🟢 정상",
                api_errors[0][:40] if has_api_err else "Open DART 응답 정상",
                tone="negative" if has_api_err else "positive",
            )

        if has_api_err:
            st.error("Open DART API 오류 상세: " + " / ".join(api_errors[:3]))
        elif ksic_matched_n == 0:
            st.info(
                "확인한 후보군 중 선택한 KSIC 대분류와 일치하는 기업이 아직 없었습니다. "
                f"특정 비상장사를 바로 찾으려면 **'{UNLISTED_DIRECT_SEARCH_LABEL}'** 또는 **`[탭 3] 특정 종목 검색`**을 이용해 보세요."
            )
        else:
            st.info(
                f"KSIC 일치 기업 {ksic_matched_n}곳 모두 {scan_state['year']}년 Open DART 재무제표(`fnlttSinglAcntAll`)가 "
                "미제출(비외감법인 또는 해당 연도 사업보고서 미등록) 상태였습니다. "
                "사이드바 사업연도를 직전 확정 연도인 **`2024`**로 변경해 다시 스캔해 보세요."
            )

        if no_fs_rows:
            st.markdown("**업종은 일치했으나 재무제표가 미등록된 비상장 법인 기본 기업개황 (`company.json`)**")
            st.dataframe(
                pd.DataFrame(no_fs_rows),
                hide_index=True,
                alt="재무제표 미등록 비상장 법인 기본 기업개황",
            )
        return

    if not selected_grades:
        st.info("표시할 등급을 1개 이상 선택해 주세요.")
        return

    top_df, filtered_count = prepare_ranked_results(
        raw_df,
        top_n=top_n,
        exclude_red_flags=exclude_red_flags,
        selected_grades=selected_grades,
        min_trading_value=0.0,
        sort_by=sort_by,
        is_unlisted=True,
    )

    _render_summary_kpi_row(
        top_df=top_df,
        raw_df=raw_df,
        scanned_count=scan_state["scanned_count"],
        filtered_count=filtered_count,
        is_unlisted=True,
    )

    caption_parts = [
        f"후보 확인: {diag.get('checked_candidates', scan_state['scanned_count'])}건",
        f"KSIC 일치: {diag.get('ksic_matched', len(raw_df))}건",
        f"재무 발견: {len(raw_df)}건",
        f"재무 DB 캐시 적중: {scan_state['cache_hits']}건",
        f"기업개황(KSIC) 신규 분류: {scan_state.get('overview_api_calls', 0)}건",
    ]
    if scan_state["skipped_count"] > 0:
        caption_parts.append(
            f"{scan_state['year']}년 재무 미제출/비외감 {scan_state['skipped_count']}건 건너뜀"
        )
    st.caption(" · ".join(caption_parts))

    if top_df.empty:
        st.info("조건(경고신호 있는 기업 제외)을 만족하는 비상장사가 없습니다.")
        return

    header_col, dl_col = st.columns([3, 1], vertical_alignment="bottom")
    with header_col:
        st.subheader(f"비상장사 상위 {len(top_df)}개 기업 ({scan_state['scope_label']} · {sort_by})")
    with dl_col:
        slug = _safe_filename_part(scan_state["scope_label"])
        csv_bytes = top_df.to_csv(index=False).encode("utf-8-sig")
        st.download_button(
            label="📥 CSV 다운로드",
            data=csv_bytes,
            file_name=f"dart_unlisted_{scan_state['year']}_{slug}_top{len(top_df)}.csv",
            mime="text/csv",
            width="stretch",
            key=f"{key_prefix}_download_csv",
        )

    has_bio_cols = any(col in top_df.columns for col in BIO_DISPLAY_COLS)
    u_view_options = ["핵심 요약", "수익·리스크(A·B)"]
    if has_bio_cols:
        u_view_options.append("바이오 특화(C)")
    u_view_options.append("전체 보기")

    u_view_mode = st.radio(
        "표시 항목",
        options=u_view_options,
        index=0,
        horizontal=True,
        key=f"{key_prefix}_view_mode",
    )
    display_df = _select_view_columns(top_df, view_mode=u_view_mode, is_unlisted=True)

    st.dataframe(
        _style_results_table(display_df),
        hide_index=True,
        column_config=_build_metric_column_config(include_identity_cols=True),
        alt=f"{scan_state['scope_label']} 비상장사 재무 지표 ({u_view_mode})",
    )
    _render_table_ai_panel(
        top_df=top_df,
        year=scan_state["year"],
        enable_ai=enable_ai,
        force_refresh=force_refresh,
        key_prefix=key_prefix,
        is_unlisted=True,
    )


st.set_page_config(page_title="Open DART 기반 기업분석", page_icon="📊", layout="wide")
_inject_fintech_theme_css()

st.markdown(
    """
    <div class="app-hero">
        <h1 class="app-hero-title"><span class="app-hero-brand">Open DART</span> <span class="app-hero-grad">기반 기업분석</span></h1>
        <p class="app-hero-subtitle">공시 및 재무 데이터 정량 분석 &amp; AI 1페이지 리포트</p>
        <div class="app-hero-divider"></div>
    </div>
    """,
    unsafe_allow_html=True,
)

for state_key in ("tab1_scan_state", "tab2_listed_state", "tab2_unlisted_state", "tab3_search_state"):
    if state_key not in st.session_state:
        st.session_state[state_key] = None
if "ai_summary_cache" not in st.session_state:
    st.session_state["ai_summary_cache"] = {}

corp_df = load_corp_map()
stock_to_corp_map = (
    dict(zip(corp_df["stock_code"], corp_df["corp_code"])) if not corp_df.empty else {}
)
macro_snapshot = get_macro_snapshot()

with st.sidebar:
    st.markdown(
        """
        <div class="sidebar-brand">
            <div class="sidebar-brand-title">📊 DART Analyzer</div>
            <div class="sidebar-brand-sub">Quant Screening &amp; AI Research</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.header("공통 설정")
    year = st.selectbox(
        "사업연도",
        ["2025", "2024", "2023"],
        index=0,
        help="재무제표를 불러올 기준 사업연도입니다. 보통 가장 최근 확정 사업보고서 연도를 선택합니다.",
    )
    required_return = st.slider(
        "RIM 요구수익률 r (%)",
        min_value=5.0,
        max_value=15.0,
        value=8.0,
        step=0.5,
        format="%.1f%%",
        help="투자자가 기대하는 최소 연간 수익률(할인율)입니다. 값을 높게 설정할수록 기준이 엄격해져 RIM 적정주가가 낮아지고(보수적), 낮게 설정할수록 적정주가가 높아집니다(낙관적). 보통 8~10%를 기준으로 봅니다.",
    )
    min_trading_value = st.number_input(
        "최소 일평균 거래대금(억원)",
        min_value=0.0,
        max_value=10000.0,
        value=0.0,
        step=5.0,
        format="%.1f",
        help="20일 일평균 거래대금이 이 값 미만인 소외·품절주를 걸러냅니다. 값을 높이면 유동성이 풍부한 중대형주 위주로 안전하게 압축됩니다.",
    )
    force_refresh = st.checkbox(
        "🔄 캐시 무시하고 새로 받기",
        value=False,
        help="체크하면 로컬 DB(SQLite)에 저장된 기존 데이터를 건너뛰고 Open DART/pykrx에서 최신 데이터를 새로 내려받습니다.",
    )
    enable_ai = st.toggle(
        "🤖 AI 공시 요약 활성화 (2-B 확장)",
        value=False,
        help="켜두면 1차 통과 종목이나 특정 검색 종목에 대해 최근 공시·주석(L/O, 고객 집중도, 우발부채 등)을 Gemini AI로 1페이지 요약합니다. (전 종목 스캔 시 자동 호출되지 않아 API 비용이 절약됩니다.)",
    )

    st.divider()
    _render_sidebar_macro_widget(macro_snapshot)

    st.divider()
    st.subheader("시장·섹터 분류 데이터")
    if st.button("🔄 섹터 정보 업데이트", width="stretch"):
        with st.spinner("KRX 시장(코스피/코스닥) 및 GICS 섹터 정보를 최신화 중..."):
            try:
                updated_df = update_sector_info()
                load_corp_map.clear()
                corp_df = updated_df
                kospi_cnt = int((updated_df["market"] == "코스피").sum())
                kosdaq_cnt = int((updated_df["market"] == "코스닥").sum())
                st.success(f"업데이트 완료! (코스피 {kospi_cnt:,} · 코스닥 {kosdaq_cnt:,} · GICS 11 섹터 반영)")
            except Exception as exc:
                st.error(f"섹터 정보 업데이트 실패: {exc}")

    kospi_n = int((corp_df["market"] == "코스피").sum()) if "market" in corp_df.columns else 0
    kosdaq_n = int((corp_df["market"] == "코스닥").sum()) if "market" in corp_df.columns else 0
    gics_mapped_n = (
        int((corp_df["gics_sector"] != DEFAULT_SECTOR).sum())
        if "gics_sector" in corp_df.columns
        else 0
    )
    st.caption(
        f"상장사 분류 (`corp_map.csv`)\n\n"
        f"- 코스피 **{kospi_n:,}** / 코스닥 **{kosdaq_n:,}**\n"
        f"- GICS 11 섹터 매핑: **{gics_mapped_n:,}개**"
    )

    st.divider()
    cache_stats = get_cache_stats()
    comp_stats = get_company_cache_stats()
    ai_stats = get_ai_cache_stats()
    st.caption(
        f"로컬 DB 캐시 (`data/financials.db`)\n\n"
        f"- 유효 재무제표: **{cache_stats['valid_entries']:,}건** (총 {cache_stats['total_entries']:,}건)\n"
        f"- 기업개황(KSIC) 캐시: **{comp_stats['classified_entries']:,}개 기업**\n"
        f"- AI 공시 요약 캐시: **{ai_stats['total_summaries']:,}건**"
    )

tab1, tab2, tab3 = st.tabs(["전 종목 검색", "항목별 검색", "특정 종목 검색"])

# ==============================================================================
# [탭 1] 전 종목 스크리닝
# ==============================================================================
with tab1:
    _render_macro_expander(macro_snapshot)
    sector_options, sector_counts = get_sector_options(corp_df)

    col_sector, col_mode = st.columns([2, 2], vertical_alignment="bottom")
    with col_sector:
        selected_sector = st.selectbox(
            "세부 업종(KRX) 필터",
            options=sector_options,
            index=0,
            format_func=lambda s: f"{s} ({sector_counts.get(s, 0):,}개)",
            help="특정 업종을 선택하면 해당 업종에 속한 상장사만 대상으로 스캔합니다.",
            key="tab1_sector",
        )
    with col_mode:
        scan_mode = st.radio(
            "스캔 대상 선택",
            options=["대표 대형주 포함 (종목코드 순)", "무작위 추출"],
            index=0,
            horizontal=True,
            key="tab1_scan_mode",
        )

    col_limit, col_topn, col_sort = st.columns([2, 2, 2], vertical_alignment="bottom")
    with col_limit:
        limit = st.slider(
            "스캔할 종목 수 (테스트용)",
            min_value=5,
            max_value=200,
            value=20,
            step=5,
            key="tab1_limit",
        )
    with col_topn:
        top_n = st.slider(
            "상위 N개 기업 보기",
            min_value=5,
            max_value=50,
            value=20,
            step=5,
            key="tab1_top_n",
        )
    with col_sort:
        sort_by = st.selectbox(
            "정렬 기준 선택",
            options=LISTED_SORT_OPTIONS,
            index=0,
            key="tab1_sort_by",
        )

    tab1_selected_grades = _render_grade_filter_bar(key_prefix="tab1")

    col_flag, col_run = st.columns([3, 1], vertical_alignment="center")
    with col_flag:
        exclude_red_flags = st.checkbox(
            "경고신호 있는 기업 제외",
            value=False,
            help="체크 시 경고신호가 '양호'인 기업만 결과 표와 CSV에 포함합니다.",
            key="tab1_exclude_flags",
        )
    with col_run:
        run_btn = st.button("🚀 스크리닝 실행", type="primary", width="stretch", key="tab1_run_btn")

    if run_btn:
        target_df = select_scan_targets(
            corp_df,
            limit=limit,
            scan_mode=scan_mode,
            sector=selected_sector,
        )
        if target_df.empty:
            st.warning(f"선택한 업종('{selected_sector}')에 스캔 가능한 상장사가 없습니다.")
            st.session_state["tab1_scan_state"] = None
        else:
            st.info(
                f"업종 **{selected_sector}** 대상 · **{scan_mode}** 기준으로 "
                f"{len(target_df)}개 종목을 종목코드 오름차순으로 스캔합니다."
            )
            st.session_state["tab1_scan_state"] = _scan_listed_targets(
                target_df=target_df,
                year=year,
                force_refresh=force_refresh,
                required_return=required_return,
                scope_label=selected_sector,
                scan_mode=scan_mode,
            )

    if st.session_state["tab1_scan_state"] is not None:
        _render_listed_results(
            scan_state=st.session_state["tab1_scan_state"],
            top_n=top_n,
            exclude_red_flags=exclude_red_flags,
            selected_grades=tab1_selected_grades,
            min_trading_value=min_trading_value,
            sort_by=sort_by,
            required_return=required_return,
            key_prefix="tab1",
            enable_ai=enable_ai,
            force_refresh=force_refresh,
            stock_to_corp=stock_to_corp_map,
        )
    elif not tab1_selected_grades:
        st.info("표시할 등급을 1개 이상 선택해 주세요.")

# ==============================================================================
# [탭 2] 항목별 검색 (상장사: 코스피/코스닥 + GICS 11 / 비상장사: KSIC 21 대분류)
# ==============================================================================
with tab2:
    entity_type = st.radio(
        "기업 구분",
        options=["상장사", "비상장사"],
        index=0,
        horizontal=True,
        key="tab2_entity_type",
    )

    if entity_type == "상장사":
        # 시장 선택 (코스피 / 코스닥) + GICS 11 섹터 선택
        mkt_col, gics_col = st.columns([1.4, 2.6], vertical_alignment="bottom")
        with mkt_col:
            st.caption("시장 선택")
            m1, m2 = st.columns(2)
            with m1:
                use_kospi = st.checkbox("코스피", value=True, key="tab2_kospi")
            with m2:
                use_kosdaq = st.checkbox("코스닥", value=True, key="tab2_kosdaq")

        selected_markets = []
        if use_kospi:
            selected_markets.append("코스피")
        if use_kosdaq:
            selected_markets.append("코스닥")

        non_spac_df = corp_df[~corp_df["corp_name"].str.contains(SPAC_PATTERN, case=False, na=False)]
        market_pool = (
            non_spac_df[non_spac_df["market"].isin(selected_markets)]
            if (selected_markets and "market" in non_spac_df.columns)
            else non_spac_df.iloc[0:0]
        )
        gics_counts = (
            market_pool["gics_sector"].value_counts().to_dict()
            if "gics_sector" in market_pool.columns
            else {}
        )
        gics_options = [ALL_LABEL] + GICS_SECTORS

        with gics_col:
            selected_gics = st.selectbox(
                "GICS 11개 섹터 선택",
                options=gics_options,
                index=0,
                format_func=lambda g: (
                    f"{ALL_LABEL} ({len(market_pool):,}개)"
                    if g == ALL_LABEL
                    else f"{g} ({gics_counts.get(g, 0):,}개)"
                ),
                key="tab2_gics_sector",
            )

        c_mode, c_lim, c_top, c_sort = st.columns([2, 1.5, 1.5, 1.8], vertical_alignment="bottom")
        with c_mode:
            t2_scan_mode = st.radio(
                "스캔 대상 선택",
                options=["대표 대형주 포함 (종목코드 순)", "무작위 추출"],
                index=0,
                horizontal=True,
                key="tab2_listed_mode",
            )
        with c_lim:
            t2_limit = st.slider(
                "스캔할 종목 수",
                min_value=5,
                max_value=200,
                value=20,
                step=5,
                key="tab2_listed_limit",
            )
        with c_top:
            t2_top_n = st.slider(
                "상위 N개 기업 보기",
                min_value=5,
                max_value=50,
                value=20,
                step=5,
                key="tab2_listed_top_n",
            )
        with c_sort:
            t2_sort_by = st.selectbox(
                "정렬 기준 선택",
                options=LISTED_SORT_OPTIONS,
                index=0,
                key="tab2_listed_sort",
            )

        t2_selected_grades = _render_grade_filter_bar(key_prefix="tab2_listed")

        t2_flag_col, t2_btn_col = st.columns([3, 1], vertical_alignment="center")
        with t2_flag_col:
            t2_exclude_flags = st.checkbox(
                "경고신호 있는 기업 제외",
                value=False,
                key="tab2_listed_exclude_flags",
            )
        with t2_btn_col:
            t2_run_listed = st.button(
                "🚀 항목별 스크리닝 실행",
                type="primary",
                width="stretch",
                key="tab2_listed_run_btn",
            )

        if t2_run_listed:
            if not selected_markets:
                st.warning("코스피 또는 코스닥 중 최소 1개 시장을 선택해주세요.")
            else:
                target_df = select_scan_targets(
                    corp_df,
                    limit=t2_limit,
                    scan_mode=t2_scan_mode,
                    markets=selected_markets,
                    gics_sector=selected_gics,
                )
                if target_df.empty:
                    st.warning("선택한 시장 및 GICS 섹터 조건에 해당하는 상장사가 없습니다.")
                    st.session_state["tab2_listed_state"] = None
                else:
                    market_label = "+".join(selected_markets)
                    scope_label = f"{market_label} · {selected_gics}"
                    is_healthcare_scan = selected_gics == HEALTHCARE_GICS
                    bio_notice = " (🧬 제약·바이오 특화 지표 자동 포함)" if is_healthcare_scan else ""
                    st.info(
                        f"**{scope_label}** 조건에 해당하는 {len(target_df)}개 상장사를 스캔합니다.{bio_notice}"
                    )
                    st.session_state["tab2_listed_state"] = _scan_listed_targets(
                        target_df=target_df,
                        year=year,
                        force_refresh=force_refresh,
                        required_return=required_return,
                        scope_label=scope_label,
                        scan_mode=t2_scan_mode,
                        include_bio=is_healthcare_scan,
                    )

        if st.session_state["tab2_listed_state"] is not None:
            _render_listed_results(
                scan_state=st.session_state["tab2_listed_state"],
                top_n=t2_top_n,
                exclude_red_flags=t2_exclude_flags,
                selected_grades=t2_selected_grades,
                min_trading_value=min_trading_value,
                sort_by=t2_sort_by,
                required_return=required_return,
                key_prefix="tab2_listed",
                enable_ai=enable_ai,
                force_refresh=force_refresh,
                stock_to_corp=stock_to_corp_map,
            )
        elif not t2_selected_grades:
            st.info("표시할 등급을 1개 이상 선택해 주세요.")

    else:
        # 비상장사 (KSIC 대분류 + Open DART 재무 지표 전용, pykrx 주가 조회 생략)
        try:
            unlisted_df = load_unlisted_corp_map()
        except Exception as exc:
            st.error(f"비상장사 목록(corp_map_all.csv)을 불러오지 못했습니다: {exc}")
            unlisted_df = pd.DataFrame()

        if not unlisted_df.empty:
            ksic_counts = unlisted_df["ksic_major"].value_counts().to_dict()
            ksic_options = (
                [UNLISTED_DIRECT_SEARCH_LABEL, ALL_LABEL]
                + KSIC_MAJOR_CATEGORIES
                + [UNCLASSIFIED_KSIC]
            )

            u_col1, u_col2 = st.columns([2.5, 1.5], vertical_alignment="bottom")
            with u_col1:
                selected_ksic = st.selectbox(
                    "KSIC 대분류 또는 직접 검색 선택",
                    options=ksic_options,
                    index=0,
                    format_func=lambda k: (
                        f"🔎 {UNLISTED_DIRECT_SEARCH_LABEL} (전체 {len(unlisted_df):,}개)"
                        if k == UNLISTED_DIRECT_SEARCH_LABEL
                        else (
                            f"{ALL_LABEL} (최근 공시순 전체 {len(unlisted_df):,}개)"
                            if k == ALL_LABEL
                            else f"{k} ({ksic_counts.get(k, 0):,}개)"
                        )
                    ),
                    help="비상장사 대부분은 최초 조회 전까지 업종이 미분류 상태이므로, 특정 기업을 찾을 때는 '전체 비상장사(기업명/코드로 바로 찾기)'를 선택하면 즉시 검색할 수 있습니다.",
                    key="tab2_ksic_major",
                )
            with u_col2:
                u_limit = st.slider(
                    "스캔할 비상장사 수 (API 한도 보호)",
                    min_value=5,
                    max_value=100,
                    value=20,
                    step=5,
                    key="tab2_unlisted_limit",
                )

            u_direct_query = ""
            if selected_ksic == UNLISTED_DIRECT_SEARCH_LABEL:
                u_direct_query = st.text_input(
                    "비상장사 기업명 또는 고유번호(8자리) 검색",
                    placeholder="예: 투썸플레이스, (주)비바리퍼블리카, 무신사, 에코프로머티 등 일부 글자만 입력 가능",
                    help="'(주)', '주식회사', 공백을 자동 제거해 부분 일치로 검색합니다. 비워 두면 최근 공시 변경일 순으로 상위 비상장사를 스캔합니다.",
                    key="tab2_unlisted_direct_query",
                )
            elif selected_ksic not in (ALL_LABEL, UNCLASSIFIED_KSIC) and ksic_counts.get(selected_ksic, 0) == 0:
                rep_n = len(REPRESENTATIVE_UNLISTED_BY_KSIC.get(selected_ksic, []))
                rep_hint = (
                    f"대표 대형 외감·사업보고서 제출 비상장사 **{rep_n}곳**을 우선 탐색한 뒤 "
                    if rep_n > 0
                    else ""
                )
                st.info(
                    f"현재 로컬 DB에 `{selected_ksic}`로 분류 캐싱된 비상장사가 0건입니다. "
                    f"스캔 실행 시 {rep_hint}최근 공시 일반 비상장사(SPC 제외)를 최대 60건까지 건너뛰며 탐색합니다. "
                    f"특정 기업을 바로 찾으려면 **'{UNLISTED_DIRECT_SEARCH_LABEL}'** 옵션을 선택해 보세요."
                )

            u_top_col, u_sort_col = st.columns([2, 2], vertical_alignment="bottom")
            with u_top_col:
                u_top_n = st.slider(
                    "상위 N개 기업 보기",
                    min_value=5,
                    max_value=50,
                    value=20,
                    step=5,
                    key="tab2_unlisted_top_n",
                )
            with u_sort_col:
                u_sort_by = st.selectbox(
                    "정렬 기준 선택",
                    options=UNLISTED_SORT_OPTIONS,
                    index=0,
                    key="tab2_unlisted_sort",
                )

            u_selected_grades = _render_grade_filter_bar(key_prefix="tab2_unlisted")

            u_flag_col, u_btn_col = st.columns([3, 1], vertical_alignment="center")
            with u_flag_col:
                u_exclude_flags = st.checkbox(
                    "경고신호 있는 기업 제외",
                    value=False,
                    key="tab2_unlisted_exclude_flags",
                )
            with u_btn_col:
                u_run_btn = st.button(
                    "🚀 비상장사 스캔",
                    type="primary",
                    width="stretch",
                    key="tab2_unlisted_run_btn",
                )

            st.caption(
                "※ 비상장사는 **상장사 전용 필터(최소 거래대금·시가총액·주가·수급)**를 적용하지 않고 "
                "Open DART 재무제표(CFS → 없을 시 OFS 자동 조회) 지표만 산출합니다. "
                "최초 조회 기업의 KSIC 업종 및 기업개황은 로컬 SQLite DB에 캐싱되어 이후 즉시 재사용됩니다."
            )

            if u_run_btn:
                overview_api_calls = 0
                progress = st.progress(0)
                status_slot = st.empty()

                # API 호출 폭주 방지를 위한 최대 탐색 시도 한도 (45~60개)
                max_attempts = min(max(u_limit * 3, 45), 60)
                is_specific_ksic = selected_ksic not in (
                    UNLISTED_DIRECT_SEARCH_LABEL,
                    ALL_LABEL,
                    UNCLASSIFIED_KSIC,
                )

                # 1단계: 우선순위 후보군 구성
                # (DB 유효 재무 캐시 -> 대표 대형 외감 비상장사 -> KSIC 캐시 -> 일반 비-SPC 비상장사)
                candidate_pool: list[dict] = []
                if selected_ksic == UNLISTED_DIRECT_SEARCH_LABEL:
                    q_clean = u_direct_query.strip()
                    if q_clean:
                        pool_df = search_corps_by_query(unlisted_df, q_clean, limit=max_attempts)
                        for r in pool_df.itertuples():
                            candidate_pool.append(
                                {
                                    "corp_code": str(r.corp_code).strip().zfill(8),
                                    "corp_name": str(r.corp_name),
                                    "induty_code": str(getattr(r, "induty_code", "") or ""),
                                    "ksic_major": str(getattr(r, "ksic_major", UNCLASSIFIED_KSIC) or UNCLASSIFIED_KSIC),
                                    "priority_source": "direct_search",
                                }
                            )
                        scope_display = f"비상장 직접검색('{q_clean}')"
                    else:
                        candidate_pool = build_unlisted_candidate_pool(
                            unlisted_df,
                            selected_ksic=ALL_LABEL,
                            bsns_year=year,
                            max_candidates=max_attempts,
                        )
                        scope_display = UNLISTED_DIRECT_SEARCH_LABEL
                else:
                    candidate_pool = build_unlisted_candidate_pool(
                        unlisted_df,
                        selected_ksic=selected_ksic,
                        bsns_year=year,
                        max_candidates=max_attempts,
                    )
                    scope_display = selected_ksic

                # 2단계: 실제 재무제표가 있는 기업을 목표 개수(u_limit)만큼 찾을 때까지 건너뛰며 수집
                results = []
                no_fs_overviews = []
                api_errors: list[str] = []
                cache_hits = 0
                skipped_count = 0
                ksic_matched_count = 0
                attempts = 0
                total_candidates = len(candidate_pool)
                include_unlisted_bio = selected_ksic in BIO_KSIC_CATEGORIES
                abort_due_to_fatal_api = False

                for item in candidate_pool:
                    if len(results) >= u_limit or abort_due_to_fatal_api:
                        break
                    attempts += 1
                    status_slot.caption(
                        f"후보 확인 중 (발견: {len(results)}개 / 시도: {attempts}개 · 목표: {u_limit}개) — "
                        f"{item['corp_name']} ({item['corp_code']})"
                    )
                    progress.progress(
                        min(
                            max(len(results) / max(u_limit, 1), attempts / max(total_candidates, 1)),
                            1.0,
                        )
                    )

                    ov_info = None
                    ksic_label = item["ksic_major"]
                    induty_code = item["induty_code"]
                    need_overview = (
                        ksic_label == UNCLASSIFIED_KSIC
                        or force_refresh
                        or selected_ksic == UNLISTED_DIRECT_SEARCH_LABEL
                        or item.get("priority_source") == "representative"
                    )
                    if need_overview:
                        ov_info = fetch_company_overview(
                            item["corp_code"],
                            corp_name=item["corp_name"],
                            force_refresh=force_refresh,
                            require_detail=(selected_ksic == UNLISTED_DIRECT_SEARCH_LABEL),
                        )
                        if not ov_info["from_cache"]:
                            overview_api_calls += 1
                        ov_status = str(ov_info.get("status", "000"))
                        if ov_status not in ("000", "013"):
                            err_msg = f"기업개황(company.json) 오류(코드 {ov_status})"
                            if err_msg not in api_errors:
                                api_errors.append(err_msg)
                            if ov_status in ("NO_KEY", "010", "011", "020"):
                                abort_due_to_fatal_api = True
                                break
                        ksic_label = ov_info["ksic_major"]
                        induty_code = ov_info["induty_code"]

                    # 특정 KSIC 대분류 선택 시 업종코드 앞 2자리 매핑 결과 일치 여부 확인
                    if is_specific_ksic and ksic_label != selected_ksic:
                        continue

                    ksic_matched_count += 1

                    # 재무제표 조회 (CFS -> 없을 시 반드시 OFS 자동 폴백)
                    row_needs_bio = (
                        include_unlisted_bio
                        or (ksic_label in BIO_KSIC_CATEGORIES)
                        or is_bio_company(corp_name=item["corp_name"])
                    )
                    if row_needs_bio:
                        df_cfs, df_ofs, from_cache = fetch_financials_pair(
                            item["corp_code"],
                            bsns_year=year,
                            force_refresh=force_refresh,
                        )
                        if not df_cfs.empty and calculate_basic_metrics(df_cfs) is not None:
                            df_fs, fs_type = df_cfs, "연결(CFS)"
                        elif not df_ofs.empty:
                            df_fs, fs_type = df_ofs, "별도(OFS)"
                        else:
                            df_fs, fs_type = pd.DataFrame(), ""
                        fs_status, fs_err = ("000" if not df_fs.empty else "013"), ""
                    else:
                        df_cfs, df_ofs = pd.DataFrame(), pd.DataFrame()
                        df_fs, fs_type, from_cache, fs_status, fs_err = fetch_financials_with_status(
                            item["corp_code"],
                            bsns_year=year,
                            force_refresh=force_refresh,
                            prefer_ofs=False,
                        )

                    if fs_status not in ("000", "013") and fs_err:
                        if fs_err not in api_errors:
                            api_errors.append(fs_err)
                        if fs_status in ("NO_KEY", "010", "011", "020"):
                            abort_due_to_fatal_api = True
                            break

                    if from_cache:
                        cache_hits += 1

                    basic_metrics = calculate_basic_metrics(df_fs)
                    # CFS에 계정이 불충분하면 반드시 OFS로 추가 폴백
                    if basic_metrics is None and fs_type == "연결(CFS)" and not row_needs_bio:
                        df_ofs_fb, fs_type_fb, _, fb_status, fb_err = fetch_financials_with_status(
                            item["corp_code"],
                            bsns_year=year,
                            force_refresh=force_refresh,
                            prefer_ofs=True,
                        )
                        if fb_status not in ("000", "013") and fb_err and fb_err not in api_errors:
                            api_errors.append(fb_err)
                        fb_metrics = calculate_basic_metrics(df_ofs_fb)
                        if fb_metrics is not None:
                            df_fs, fs_type, basic_metrics = df_ofs_fb, fs_type_fb, fb_metrics

                    if basic_metrics:
                        bio_cols = {}
                        bio_metrics_obj = None
                        merged_flag = basic_metrics["경고신호"]
                        if row_needs_bio:
                            bio_metrics_obj = calculate_bio_metrics(df_cfs, df_ofs)
                            bio_cols = {
                                "개발비자산화(%)": bio_metrics_obj["개발비자산화(%)"],
                                "Cash_Runway(년)": _fmt_runway_cell(bio_metrics_obj["Cash_Runway(년)"]),
                                "법차손비율(%)": bio_metrics_obj["법차손비율(%)"],
                                "매출30억요건": bio_metrics_obj["매출30억요건"],
                            }
                            merged_flag = _merge_red_flags(merged_flag, bio_metrics_obj["_bio_flags_list"])

                        u_score = calculate_total_score(
                            basic_metrics={**basic_metrics, "경고신호": merged_flag},
                            valuation_metrics=None,
                            bio_metrics=bio_metrics_obj,
                            is_listed=False,
                        )

                        basic_rest = {k: v for k, v in basic_metrics.items() if k != "경고신호"}
                        results.append(
                            {
                                "고유번호": item["corp_code"],
                                "기업명": item["corp_name"],
                                "종합점수": u_score["종합점수"],
                                "등급": u_score["등급"],
                                "판정": u_score["판정"],
                                "KSIC 대분류": ksic_label,
                                "업종코드": induty_code or "-",
                                "재무제표": fs_type,
                                **basic_rest,
                                **bio_cols,
                                "경고신호": merged_flag,
                            }
                        )
                    else:
                        skipped_count += 1
                        if len(no_fs_overviews) < 15:
                            if ov_info is None:
                                ov_info = fetch_company_overview(
                                    item["corp_code"],
                                    corp_name=item["corp_name"],
                                    force_refresh=force_refresh,
                                    require_detail=True,
                                )
                                if not ov_info["from_cache"]:
                                    overview_api_calls += 1
                            det = ov_info.get("detail") or {}
                            no_fs_overviews.append(
                                {
                                    "고유번호": item["corp_code"],
                                    "기업명": item["corp_name"],
                                    "대표자명": det.get("ceo_nm") or "-",
                                    "설립일": det.get("est_dt") or "-",
                                    "KSIC 대분류": ov_info.get("ksic_major") or ksic_label,
                                    "업종코드": ov_info.get("induty_code") or "-",
                                    "주소": det.get("adres") or "-",
                                }
                            )

                progress.progress(1.0)
                status_slot.empty()
                load_unlisted_corp_map.clear()
                st.session_state["tab2_unlisted_state"] = {
                    "raw_df": pd.DataFrame(results),
                    "no_fs_overviews": no_fs_overviews,
                    "diagnostics": {
                        "checked_candidates": attempts,
                        "ksic_matched": ksic_matched_count,
                        "no_fs_count": skipped_count,
                        "api_errors": api_errors,
                        "max_attempts": max_attempts,
                    },
                    "year": year,
                    "scope_label": scope_display,
                    "scanned_count": attempts,
                    "cache_hits": cache_hits,
                    "skipped_count": skipped_count,
                    "overview_api_calls": overview_api_calls,
                }

            if st.session_state["tab2_unlisted_state"] is not None:
                _render_unlisted_results(
                    scan_state=st.session_state["tab2_unlisted_state"],
                    top_n=u_top_n,
                    exclude_red_flags=u_exclude_flags,
                    selected_grades=u_selected_grades,
                    sort_by=u_sort_by,
                    key_prefix="tab2_unlisted",
                    enable_ai=enable_ai,
                    force_refresh=force_refresh,
                )
            elif not u_selected_grades:
                st.info("표시할 등급을 1개 이상 선택해 주세요.")

# ==============================================================================
# [탭 3] 특정 종목 검색 (상장사 + 비상장사 포함 검색 옵션)
# ==============================================================================
with tab3:
    with st.form("stock_search_form"):
        col_input, col_opt, col_btn = st.columns([3.2, 1.3, 1.1], vertical_alignment="bottom")
        with col_input:
            query = st.text_input(
                "기업명 또는 종목코드·고유번호 입력",
                placeholder="예: 삼성전자, 005930, (주)투썸플레이스, 비바리퍼블리카, 무신사",
                help="'(주)', '주식회사', 공백을 자동 제거해 부분 일치로 검색하며 종목코드(6자리)·DART 고유번호(8자리)도 지원합니다.",
            )
        with col_opt:
            include_unlisted = st.checkbox(
                "비상장사 포함 검색",
                value=True,
                help="체크 시 Open DART 전체 기업 목록(corp_map_all.csv)에서 비상장 법인까지 함께 검색합니다. 해제하면 상장사만 검색합니다.",
            )
        with col_btn:
            search_btn = st.form_submit_button("🔍 종목 분석", type="primary", width="stretch")

    if search_btn and query.strip():
        with st.spinner("종목 검색, 재무제표 및 시장·수급 데이터 조회 중..."):
            q = query.strip()
            unlisted_hint_count = 0

            if include_unlisted:
                try:
                    all_df = load_corp_map_all()
                    listed_lookup = corp_df.set_index("corp_code")[["market", "sector", "gics_sector"]].to_dict(
                        "index"
                    )
                    matched = search_corps_by_query(all_df, q)
                except Exception as exc:
                    st.error(f"전체 기업 목록 검색 중 오류가 발생했습니다: {exc}")
                    matched = pd.DataFrame()
            else:
                listed_lookup = {}
                matched = search_corps_by_query(corp_df, q)
                if matched.empty:
                    try:
                        all_df = load_corp_map_all()
                        unlisted_hint_count = len(search_corps_by_query(all_df, q))
                    except Exception:
                        unlisted_hint_count = 0

            if matched.empty:
                st.session_state["tab3_search_state"] = {
                    "query": q,
                    "total_matched": 0,
                    "cards": [],
                    "unlisted_hint_count": unlisted_hint_count,
                }
            else:
                cards = []
                for row in matched.head(5).itertuples():
                    stock_code = str(getattr(row, "stock_code", "") or "").strip()
                    is_listed = stock_code != ""

                    meta = listed_lookup.get(row.corp_code, {})
                    market_badge = getattr(row, "market", meta.get("market", DEFAULT_MARKET))
                    gics_badge = getattr(row, "gics_sector", meta.get("gics_sector", DEFAULT_SECTOR))
                    sector_badge = getattr(row, "sector", meta.get("sector", DEFAULT_SECTOR))
                    is_bio_target = is_bio_company(
                        corp_name=row.corp_name,
                        gics_sector=gics_badge if is_listed else "",
                        sector=sector_badge if is_listed else "",
                    )

                    if is_bio_target:
                        df_cfs, df_ofs, from_cache = fetch_financials_pair(
                            row.corp_code,
                            bsns_year=year,
                            force_refresh=force_refresh,
                        )
                        if not df_cfs.empty and calculate_basic_metrics(df_cfs) is not None:
                            df_fs, fs_type = df_cfs, "연결(CFS)"
                        elif not df_ofs.empty:
                            df_fs, fs_type = df_ofs, "별도(OFS)"
                        else:
                            df_fs, fs_type = pd.DataFrame(), ""
                        bio_metrics = calculate_bio_metrics(df_cfs, df_ofs)
                    else:
                        df_fs, fs_type, from_cache = fetch_financials_with_fallback(
                            row.corp_code,
                            bsns_year=year,
                            force_refresh=force_refresh,
                        )
                        bio_metrics = None

                    basic_metrics = calculate_basic_metrics(df_fs)
                    # CFS에 계정이 불충분하면 OFS로 추가 폴백
                    if basic_metrics is None and fs_type == "연결(CFS)" and not is_bio_target:
                        df_ofs_fb, fs_type_fb, _ = fetch_financials_with_fallback(
                            row.corp_code,
                            bsns_year=year,
                            force_refresh=force_refresh,
                            prefer_ofs=True,
                        )
                        fb_metrics = calculate_basic_metrics(df_ofs_fb)
                        if fb_metrics is not None:
                            df_fs, fs_type, basic_metrics = df_ofs_fb, fs_type_fb, fb_metrics

                    f_details = calculate_f_score_details(df_fs)
                    overview_info = None

                    if is_listed:
                        market_info = fetch_market_snapshot(stock_code, force_refresh=force_refresh)
                        val_metrics = calculate_valuation_metrics(
                            df_fs,
                            market_info,
                            required_return=required_return,
                        )
                        title_text = f"{row.corp_name} ({stock_code})"
                        caption_text = (
                            f"사업연도: {year}년 · 시장: {market_badge} · GICS: {gics_badge} · "
                            f"업종: {sector_badge} · 기준: {fs_type or '재무제표 없음'} · "
                            f"재무출처: {'로컬 DB 캐시' if from_cache else 'Open DART API'} · "
                            f"시장기준일: {market_info.get('as_of_date') or '미조회'}"
                        )
                    else:
                        val_metrics = {}
                        overview_info = fetch_company_overview(
                            row.corp_code,
                            corp_name=row.corp_name,
                            force_refresh=force_refresh,
                            require_detail=True,
                        )
                        title_text = f"{row.corp_name} (비상장 · {row.corp_code})"
                        caption_text = (
                            f"사업연도: {year}년 · 구분: 비상장사 · KSIC: {overview_info['ksic_major']} · "
                            f"기준: {fs_type or '재무제표 없음'} · "
                            f"재무출처: {'로컬 DB 캐시' if from_cache else 'Open DART API'}"
                        )

                    cards.append(
                        {
                            "corp_code": row.corp_code,
                            "corp_name": row.corp_name,
                            "stock_code": stock_code,
                            "is_listed": is_listed,
                            "is_bio": is_bio_target,
                            "year": year,
                            "title_text": title_text,
                            "caption_text": caption_text,
                            "basic_metrics": basic_metrics,
                            "f_details": f_details,
                            "val_metrics": val_metrics,
                            "bio_metrics": bio_metrics,
                            "overview": overview_info,
                        }
                    )

                st.session_state["tab3_search_state"] = {
                    "query": q,
                    "total_matched": len(matched),
                    "cards": cards,
                    "unlisted_hint_count": 0,
                }
    elif search_btn:
        st.warning("검색할 기업명 또는 종목코드를 입력해주세요.")

    tab3_state = st.session_state.get("tab3_search_state")
    if tab3_state is not None:
        if not tab3_state["cards"]:
            st.warning(f"'{tab3_state['query']}'에 해당하는 기업을 찾을 수 없습니다.")
            hint_cnt = tab3_state.get("unlisted_hint_count", 0)
            if hint_cnt > 0:
                st.info(
                    f"💡 **'비상장사 포함 검색'**을 체크하면 `{tab3_state['query']}`와 일치하는 비상장 법인 **{hint_cnt:,}건**을 찾을 수 있습니다."
                )
        else:
            st.caption(
                f"검색 결과 상위 {len(tab3_state['cards'])}개 기업을 표시합니다. "
                f"(전체 일치 {tab3_state['total_matched']}개)"
            )

            for card in tab3_state["cards"]:
                basic_metrics = card["basic_metrics"]
                f_details = card["f_details"]
                bio_metrics = card["bio_metrics"]
                is_listed = card["is_listed"]
                card_year = card["year"]

                # 사이드바 요구수익률(r) 변경 시 탭 3 RIM 적정주가·안전마진도 즉시 재계산
                val_public = {}
                if is_listed and card["val_metrics"]:
                    val_public = {
                        k: v for k, v in card["val_metrics"].items() if k not in INTERNAL_META_COLS
                    }
                    rim_p, mos = compute_rim_valuation(
                        equity=card["val_metrics"].get("_rim_equity"),
                        roe_pct=card["val_metrics"].get("_rim_roe"),
                        shares=card["val_metrics"].get("_rim_shares"),
                        close_price=card["val_metrics"].get("_rim_close"),
                        required_return=required_return,
                    )
                    val_public["RIM적정주가"] = rim_p
                    val_public["안전마진(%)"] = mos

                with st.container(border=True):
                    st.subheader(card["title_text"])
                    st.caption(card["caption_text"])

                    if basic_metrics:
                        # 100점 종합 스코어·등급·판정 배너 (기업명 바로 아래 상단 배치)
                        merged_card_flag = basic_metrics["경고신호"]
                        if bio_metrics is not None:
                            merged_card_flag = _merge_red_flags(
                                merged_card_flag, bio_metrics.get("_bio_flags_list", [])
                            )
                        card_score = calculate_total_score(
                            basic_metrics={**basic_metrics, "경고신호": merged_card_flag},
                            valuation_metrics=val_public if is_listed else None,
                            bio_metrics=bio_metrics,
                            is_listed=is_listed,
                        )
                        _render_score_banner(card_score, is_listed=is_listed)

                        flag_text = basic_metrics["경고신호"]
                        if flag_text == "양호":
                            st.success("회계 경고신호: 양호")
                        else:
                            st.warning(f"회계 경고신호 감지: {flag_text}")

                        # 1줄: 핵심 퀄리티 (5열 화이트 KPI 카드 그리드)
                        f_score_display = (
                            f"{f_details['score']} / {f_details['possible']}점"
                            if f_details["score"] is not None
                            else "평가불가"
                        )
                        st.markdown(
                            '<div class="kpi-section-label">핵심 퀄리티 (Quality)</div>',
                            unsafe_allow_html=True,
                        )
                        q1, q2, q3, q4, q5 = st.columns(5)
                        with q1:
                            _render_kpi_card(
                                "F-Score",
                                f_score_display,
                                "Piotroski 9점 만점",
                                tone="accent",
                                help_text=METRIC_HELP["F-Score"],
                            )
                        with q2:
                            _render_kpi_card(
                                "GP/A",
                                _fmt_pct(basic_metrics["GP/A(%)"]),
                                f"RMW {_fmt_pct(basic_metrics['RMW(%)'])}",
                                help_text=f"{METRIC_HELP['GP/A(%)']} | RMW: {METRIC_HELP['RMW(%)']}",
                            )
                        with q3:
                            _render_kpi_card(
                                "ROE",
                                _fmt_pct(basic_metrics["ROE(%)"]),
                                "자기자본이익률",
                                help_text=METRIC_HELP["ROE(%)"],
                            )
                        with q4:
                            rg = basic_metrics["매출성장률(%)"]
                            rg_tone = "positive" if (rg is not None and rg > 0) else ("negative" if (rg is not None and rg < 0) else "default")
                            _render_kpi_card(
                                "매출성장률",
                                _fmt_pct(rg, signed=True),
                                f"총자산증가 {_fmt_pct(basic_metrics['총자산증가율_CMA(%)'], signed=True)}",
                                tone=rg_tone,
                                help_text=METRIC_HELP["매출성장률(%)"],
                            )
                        with q5:
                            _render_kpi_card(
                                "영업이익률",
                                _fmt_pct(basic_metrics["영업이익률(%)"]),
                                "매출 대비 영업이익",
                                help_text=METRIC_HELP["영업이익률(%)"],
                            )

                        # 2줄: 현금 · 리스크 (5열 화이트 KPI 카드 그리드)
                        st.markdown(
                            '<div class="kpi-section-label">현금흐름 · 재무 리스크 (Cash &amp; Risk)</div>',
                            unsafe_allow_html=True,
                        )
                        r1, r2, r3, r4, r5 = st.columns(5)
                        with r1:
                            _render_kpi_card(
                                "FCF(억원)",
                                _fmt_eok(basic_metrics["FCF(억원)"]),
                                f"OCF {_fmt_eok(basic_metrics['OCF(억원)'])}",
                                help_text=METRIC_HELP["FCF(억원)"],
                            )
                        with r2:
                            nc = basic_metrics["순현금(억원)"]
                            nc_tone = "positive" if (nc is not None and nc > 0) else ("negative" if (nc is not None and nc < 0) else "default")
                            _render_kpi_card(
                                "순현금(억원)",
                                _fmt_eok(nc),
                                "현금성자산 - 차입금",
                                tone=nc_tone,
                                help_text=METRIC_HELP["순현금(억원)"],
                            )
                        with r3:
                            _render_kpi_card(
                                "부채비율",
                                _fmt_pct(basic_metrics["부채비율(%)"]),
                                f"유동비율 {_fmt_pct(basic_metrics['유동비율(%)'])}",
                                help_text=METRIC_HELP["부채비율(%)"],
                            )
                        with r4:
                            acc = basic_metrics["발생액비율(%)"]
                            acc_tone = "negative" if (acc is not None and acc > 10) else "default"
                            _render_kpi_card(
                                "발생액비율",
                                _fmt_pct(acc),
                                f"선급금비중 {_fmt_pct(basic_metrics['선급금비중(%)'])}",
                                tone=acc_tone,
                                help_text=METRIC_HELP["발생액비율(%)"],
                            )
                        with r5:
                            if flag_text == "양호":
                                _render_kpi_card(
                                    "경고신호",
                                    "🟢 양호",
                                    "특이 회계리스크 없음",
                                    tone="positive",
                                    help_text=METRIC_HELP["경고신호"],
                                )
                            else:
                                flag_items = [x.strip() for x in flag_text.split(",") if x.strip()]
                                _render_kpi_card(
                                    "경고신호",
                                    f"⚠️ {len(flag_items)}건 주의",
                                    flag_items[0] if flag_items else flag_text,
                                    tone="negative",
                                    help_text=METRIC_HELP["경고신호"],
                                )

                        # 3줄: 밸류에이션 · 수급 (상장사만, 5열 화이트 KPI 카드 그리드)
                        if is_listed:
                            st.markdown(
                                '<div class="kpi-section-label">밸류에이션 · 수급 (Valuation &amp; Flow)</div>',
                                unsafe_allow_html=True,
                            )
                            v1, v2, v3, v4, v5 = st.columns(5)
                            with v1:
                                _render_kpi_card(
                                    "현재가",
                                    _fmt_won(val_public["현재가"]),
                                    f"시총 {_fmt_eok(val_public['시총(억원)'])}",
                                    help_text=METRIC_HELP["현재가"],
                                )
                            with v2:
                                _render_kpi_card(
                                    "RIM적정주가",
                                    _fmt_won(val_public["RIM적정주가"]),
                                    f"요구수익률 r={required_return:.1f}%",
                                    tone="accent",
                                    help_text=METRIC_HELP["RIM적정주가"],
                                )
                            with v3:
                                mos_val = val_public["안전마진(%)"]
                                mos_tone = (
                                    "positive"
                                    if (mos_val is not None and mos_val > 0)
                                    else ("negative" if (mos_val is not None and mos_val < 0) else "default")
                                )
                                _render_kpi_card(
                                    "안전마진",
                                    _fmt_pct(mos_val, signed=True),
                                    "S-RIM 기준 저평가도",
                                    tone=mos_tone,
                                    help_text=METRIC_HELP["안전마진(%)"],
                                )
                            with v4:
                                _render_kpi_card(
                                    "PER / PBR",
                                    f"{_fmt_mult(val_public['PER'])} / {_fmt_mult(val_public['PBR'])}",
                                    f"P/CF {_fmt_mult(val_public['P/CF'])} · EV/EBITDA {_fmt_mult(val_public['EV/EBITDA'])}",
                                    help_text=f"PER: {METRIC_HELP['PER']} | PBR: {METRIC_HELP['PBR']}",
                                )
                            with v5:
                                _render_kpi_card(
                                    "외인·기관 20일 수급",
                                    f"{_fmt_eok(val_public['외인순매수20일(억)'], signed=True)} / "
                                    f"{_fmt_eok(val_public['기관순매수20일(억)'], signed=True)}",
                                    f"일평균 거래대금 {_fmt_eok(val_public['20일일평균거래대금(억)'])}",
                                    help_text=METRIC_HELP["외인수급"],
                                )

                        st.space("small")

                        # 제약·바이오 해당 종목 시 모듈 C 특화 점검 섹션 자동 표시
                        if bio_metrics is not None:
                            with st.container(border=True):
                                st.subheader("🧬 제약·바이오 특화 점검 (모듈 C)")
                                st.caption(
                                    f"법차손·연 매출 30억 요건 산출 기준: {bio_metrics['_bio_stat_basis'] or '데이터 없음'}"
                                )
                                bio_flag_text = bio_metrics["바이오경고신호"]
                                if bio_flag_text == "양호":
                                    st.success("바이오 특화 경고신호: 양호")
                                else:
                                    st.warning(f"바이오 특화 경고신호 감지: {bio_flag_text}")

                                b1, b2, b3, b4 = st.columns(4)
                                with b1:
                                    _render_kpi_card(
                                        "개발비 자산화 비중 (B-01)",
                                        _fmt_pct(bio_metrics["개발비자산화(%)"]),
                                        "30% 초과 시 주의",
                                        tone="negative"
                                        if (
                                            bio_metrics["개발비자산화(%)"] is not None
                                            and bio_metrics["개발비자산화(%)"] > 30
                                        )
                                        else "default",
                                        help_text=METRIC_HELP["개발비자산화(%)"],
                                    )
                                with b2:
                                    rw_val = bio_metrics["Cash_Runway(년)"]
                                    rw_tone = (
                                        "positive"
                                        if rw_val == "흑자(안전)"
                                        else (
                                            "negative"
                                            if isinstance(rw_val, (int, float)) and rw_val < 1.5
                                            else "default"
                                        )
                                    )
                                    _render_kpi_card(
                                        "Cash Runway (B-03)",
                                        _fmt_runway_kpi(rw_val),
                                        "1.5년 미만 시 증자·CB 주의",
                                        tone=rw_tone,
                                        help_text=METRIC_HELP["Cash_Runway(년)"],
                                    )
                                with b3:
                                    ebt_r = bio_metrics["법차손비율(%)"]
                                    _render_kpi_card(
                                        "법차손 비율 (B-04)",
                                        _fmt_pct(ebt_r),
                                        "50% 이상 시 관리종목 리스크",
                                        tone="negative" if (ebt_r is not None and ebt_r >= 50) else "default",
                                        help_text=METRIC_HELP["법차손비율(%)"],
                                    )
                                with b4:
                                    r30 = bio_metrics["매출30억요건"] or "N/A"
                                    _render_kpi_card(
                                        "연 매출 30억 요건 (B-05)",
                                        r30,
                                        "코스닥 별도 매출 기준",
                                        tone="positive"
                                        if r30 == "충족"
                                        else ("negative" if r30 == "미달(주의)" else "default"),
                                        help_text=METRIC_HELP["매출30억요건"],
                                    )

                        if f_details["items"]:
                            with st.expander(
                                f"Piotroski F-Score 9개 항목 상세 보기 ({f_score_display})"
                            ):
                                f_df = pd.DataFrame(f_details["items"])
                                st.dataframe(
                                    f_df,
                                    hide_index=True,
                                    column_config={
                                        "번호": st.column_config.NumberColumn("번호", format="%d"),
                                        "점수": st.column_config.NumberColumn("점수", format="%d"),
                                    },
                                    alt=f"{card['corp_name']} Piotroski F-Score 9개 항목 상세표",
                                )
                    else:
                        if not is_listed:
                            st.info(
                                "Open DART에 등록된 재무제표(감사/사업보고서)가 없는 비상장 법인입니다."
                            )
                            st.caption(
                                f"선택한 {card_year}년 재무 데이터가 비어 있습니다. "
                                "외부감사 대상이 아닌 비외감법인이거나 해당 연도 감사·사업보고서 미제출 기업일 수 있습니다. "
                                "(사이드바에서 직전 사업연도인 `2024`로 변경해 재조회해 보세요.)"
                            )
                            _render_company_overview_card(
                                card.get("overview"),
                                corp_name=card["corp_name"],
                                corp_code=card["corp_code"],
                            )
                        else:
                            st.warning(f"{card_year}년 재무 데이터를 가져오지 못했습니다.")

                    # AI 공시 요약 토글 활성화 시 2-B 1페이지 요약 섹션 표시
                    if enable_ai:
                        with st.container(border=True):
                            ai_h_col, ai_b1_col, ai_b2_col = st.columns(
                                [2.6, 1.2, 1.0], vertical_alignment="bottom"
                            )
                            with ai_h_col:
                                st.subheader("🤖 AI 공시·주석 1페이지 요약")
                            with ai_b1_col:
                                gen_btn = st.button(
                                    "🤖 AI 요약 생성",
                                    type="primary",
                                    width="stretch",
                                    key=f"tab3_ai_gen_{card['corp_code']}",
                                )
                            with ai_b2_col:
                                ref_btn = st.button(
                                    "🔄 새로고침",
                                    width="stretch",
                                    key=f"tab3_ai_ref_{card['corp_code']}",
                                )

                            cache_key = (card["corp_code"], str(card_year))
                            if gen_btn or ref_btn:
                                with st.spinner(
                                    f"{card['corp_name']}의 최근 공시·사업보고서 주석을 Gemini로 분석 중..."
                                ):
                                    ai_res = analyze_disclosures(
                                        corp_code=card["corp_code"],
                                        corp_name=card["corp_name"],
                                        bsns_year=card_year,
                                        is_bio=card["is_bio"],
                                        force_refresh=(force_refresh or ref_btn),
                                    )
                                st.session_state["ai_summary_cache"][cache_key] = ai_res

                            shown_ai = st.session_state["ai_summary_cache"].get(cache_key)
                            if shown_ai is None:
                                db_cached = get_cached_ai_summary(card["corp_code"], card_year)
                                if db_cached is not None:
                                    shown_ai = {"status": "ok", "from_cache": True, **db_cached}

                            if shown_ai is not None:
                                _render_ai_report_box(shown_ai)
                            else:
                                st.caption(
                                    "버튼을 눌러 최근 1년 주요 공시와 사업보고서 주석을 AI로 1페이지 요약해보세요."
                                )
