from __future__ import annotations

import math
import os
import shutil
import tempfile
from datetime import datetime, timedelta
from typing import Any

import pandas as pd
import streamlit as st


def _ensure_ascii_ca_bundle() -> None:
    """
    Windows 한글 경로('문서' 등)에서 yfinance 내부 curl_cffi가 certifi cacert.pem을
    읽지 못해 발생하는 SSL 오류를 방지하기 위해 ASCII 임시 경로로 인증서를 복사한다.
    """
    try:
        import certifi

        src = certifi.where()
        if src and not src.isascii():
            dst = os.path.join(tempfile.gettempdir(), "company_analysis_cacert.pem")
            if not dst.isascii():
                dst = os.path.join("C:\\Temp", "company_analysis_cacert.pem")
                os.makedirs(os.path.dirname(dst), exist_ok=True)
            if (not os.path.exists(dst)) or (os.path.getmtime(src) > os.path.getmtime(dst)):
                shutil.copyfile(src, dst)
            os.environ["CURL_CA_BUNDLE"] = dst
            os.environ["SSL_CERT_FILE"] = dst
            os.environ["REQUESTS_CA_BUNDLE"] = dst
            certifi.where = lambda _dst=dst: _dst  # type: ignore[assignment]
    except Exception:
        pass


_ensure_ascii_ca_bundle()


def _safe_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
        return None if (math.isnan(f) or math.isinf(f)) else f
    except (TypeError, ValueError):
        return None


def _extract_close_series(df: pd.DataFrame | None) -> pd.Series:
    if df is None or df.empty:
        return pd.Series(dtype="float64")
    if isinstance(df.columns, pd.MultiIndex):
        if "Close" in df.columns.get_level_values(0):
            s = df["Close"]
            if isinstance(s, pd.DataFrame):
                s = s.iloc[:, 0]
        else:
            s = df.iloc[:, 0]
    elif "Close" in df.columns:
        s = df["Close"]
    else:
        s = df.iloc[:, 0]
    s = pd.to_numeric(s, errors="coerce").dropna()
    if hasattr(s.index, "tz") and s.index.tz is not None:
        s.index = s.index.tz_localize(None)
    return s.sort_index()


def _fetch_close_history(yf_symbol: str, fdr_symbol: str | None = None, period: str = "2y") -> pd.Series:
    """yfinance로 종가 시계열을 우선 조회하고 실패 시 FinanceDataReader로 보조 조회한다."""
    try:
        import yfinance as yf

        hist = yf.Ticker(yf_symbol).history(period=period, auto_adjust=False)
        series = _extract_close_series(hist)
        if not series.empty:
            return series
    except Exception:
        pass

    if fdr_symbol:
        try:
            import FinanceDataReader as fdr

            start_dt = (datetime.today() - timedelta(days=760)).strftime("%Y-%m-%d")
            df = fdr.DataReader(fdr_symbol, start_dt)
            series = _extract_close_series(df)
            if not series.empty:
                return series
        except Exception:
            pass

    return pd.Series(dtype="float64")


def _build_macro_item(
    key: str,
    label: str,
    symbol: str,
    unit: str,
    yf_symbol: str,
    fdr_symbol: str | None = None,
    is_rate: bool = False,
) -> dict[str, Any]:
    """단일 거시 지표(환율·금리·유가)의 현재가, 전일/20일 변화량 및 등락률을 계산한다."""
    empty = {
        "key": key,
        "label": label,
        "symbol": symbol,
        "unit": unit,
        "price": None,
        "chg_1d": None,
        "chg_1d_pct": None,
        "chg_20d": None,
        "chg_20d_pct": None,
        "as_of": None,
    }
    try:
        s = _fetch_close_history(yf_symbol=yf_symbol, fdr_symbol=fdr_symbol, period="3mo")
        if s.empty:
            return empty

        curr = _safe_float(s.iloc[-1])
        if curr is None:
            return empty
        if is_rate and curr > 25.0:
            s = s / 10.0
            curr = curr / 10.0

        prev_1d = _safe_float(s.iloc[-2]) if len(s) >= 2 else None
        prev_20d = _safe_float(s.iloc[-21]) if len(s) >= 21 else (_safe_float(s.iloc[0]) if len(s) >= 2 else None)

        chg_1d = round(curr - prev_1d, 3 if is_rate else 2) if prev_1d is not None else None
        chg_1d_pct = round((curr - prev_1d) / abs(prev_1d) * 100.0, 2) if (prev_1d is not None and prev_1d != 0) else None
        chg_20d = round(curr - prev_20d, 3 if is_rate else 2) if prev_20d is not None else None
        chg_20d_pct = round((curr - prev_20d) / abs(prev_20d) * 100.0, 2) if (prev_20d is not None and prev_20d != 0) else None

        as_of_idx = s.index[-1]
        as_of = as_of_idx.strftime("%Y-%m-%d") if hasattr(as_of_idx, "strftime") else str(as_of_idx)

        return {
            "key": key,
            "label": label,
            "symbol": symbol,
            "unit": unit,
            "price": round(curr, 2),
            "chg_1d": chg_1d,
            "chg_1d_pct": chg_1d_pct,
            "chg_20d": chg_20d,
            "chg_20d_pct": chg_20d_pct,
            "as_of": as_of,
        }
    except Exception:
        return empty


def _build_market_signal(
    key: str,
    name: str,
    yf_symbol: str,
    fdr_symbol: str | None = None,
) -> dict[str, Any]:
    """주요 지수(코스피·코스닥·나스닥)의 월봉 종가 vs 10개월 이동평균선(10MA) 신호등을 판별한다."""
    empty = {
        "key": key,
        "name": name,
        "symbol": yf_symbol,
        "close": None,
        "ma10": None,
        "diff_pct": None,
        "chg_1d_pct": None,
        "chg_20d_pct": None,
        "is_bullish": None,
        "status": "⚪ 조회 불가",
        "short_status": "⚪ 미조회",
        "as_of": None,
    }
    try:
        s = _fetch_close_history(yf_symbol=yf_symbol, fdr_symbol=fdr_symbol, period="2y")
        if s.empty:
            return empty

        curr = _safe_float(s.iloc[-1])
        if curr is None:
            return empty

        prev_1d = _safe_float(s.iloc[-2]) if len(s) >= 2 else None
        prev_20d = _safe_float(s.iloc[-21]) if len(s) >= 21 else None
        chg_1d_pct = round((curr - prev_1d) / abs(prev_1d) * 100.0, 2) if (prev_1d is not None and prev_1d != 0) else None
        chg_20d_pct = round((curr - prev_20d) / abs(prev_20d) * 100.0, 2) if (prev_20d is not None and prev_20d != 0) else None

        # 월봉 종가 기준 10개월 이동평균선 계산
        monthly = s.resample("ME").last().dropna()
        ma10_series = monthly.rolling(window=10).mean().dropna()
        ma10 = _safe_float(ma10_series.iloc[-1]) if not ma10_series.empty else None

        diff_pct = round((curr - ma10) / ma10 * 100.0, 2) if (ma10 is not None and ma10 > 0) else None
        if ma10 is None:
            is_bullish = None
            status = "⚪ 조회 불가"
            short_status = "⚪ 미조회"
        elif curr >= ma10:
            is_bullish = True
            status = "🟢 위험자산 선호(상승장)"
            short_status = "🟢 상승장"
        else:
            is_bullish = False
            status = "🔴 보수적 대응(하락장)"
            short_status = "🔴 하락장"

        as_of_idx = s.index[-1]
        as_of = as_of_idx.strftime("%Y-%m-%d") if hasattr(as_of_idx, "strftime") else str(as_of_idx)

        return {
            "key": key,
            "name": name,
            "symbol": yf_symbol,
            "close": round(curr, 2),
            "ma10": round(ma10, 2) if ma10 is not None else None,
            "diff_pct": diff_pct,
            "chg_1d_pct": chg_1d_pct,
            "chg_20d_pct": chg_20d_pct,
            "is_bullish": is_bullish,
            "status": status,
            "short_status": short_status,
            "as_of": as_of,
        }
    except Exception:
        return empty


def build_macro_insights(snapshot: dict[str, Any]) -> list[str]:
    """거시 지표 및 시장 신호등 수치에 기반한 투자 환경 해석 코멘트를 생성한다."""
    comments: list[str] = []
    macro = snapshot.get("macro") or {}
    markets = snapshot.get("markets") or []

    # 1) 시장 신호등 종합 해석
    valid_mkts = [m for m in markets if m.get("is_bullish") is not None]
    if valid_mkts:
        bull_cnt = sum(1 for m in valid_mkts if m["is_bullish"])
        total_cnt = len(valid_mkts)
        if bull_cnt == total_cnt:
            comments.append(
                f"🟢 **시장 추세 ({bull_cnt}/{total_cnt} 상승장)**: 코스피·코스닥·나스닥 모두 월봉 10MA 상회 — 위험자산 선호 국면으로 성장·주도주 비중 확대에 우호적입니다."
            )
        elif bull_cnt == 0:
            comments.append(
                f"🔴 **시장 추세 (0/{total_cnt} 하락장)**: 주요 지수 모두 월봉 10MA 하회 — 보수적 대응 구간으로 순현금·저부채·안전마진 상위 종목 중심의 방어적 선별이 유리합니다."
            )
        else:
            bull_names = ", ".join(m["name"] for m in valid_mkts if m["is_bullish"])
            comments.append(
                f"🟡 **시장 추세 혼조 ({bull_cnt}/{total_cnt} 상승장 · 강세: {bull_names})**: 지수별 차별화 국면으로 추세가 살아있는 시장·섹터 중심의 선별 접근이 유효합니다."
            )

    # 2) 원/달러 환율 해석
    fx = macro.get("usd_krw") or {}
    fx_px = fx.get("price")
    if fx_px is not None:
        if fx_px >= 1400:
            comments.append(
                f"💵 **고환율 구간 ({fx_px:,.1f}원)**: 반도체·자동차·조선 등 수출주 실적에 우호적이나, 원재료 수입 비중이 높은 내수·항공·식품주는 원가 부담을 점검하세요."
            )
        elif fx_px <= 1280:
            comments.append(
                f"💵 **원화 강세 구간 ({fx_px:,.1f}원)**: 외국인 수급 유입 및 내수·수입 원재료 비중이 높은 업종에 우호적입니다."
            )
        else:
            comments.append(
                f"💵 **중립 환율 구간 ({fx_px:,.1f}원)**: 환율 변동에 따른 업종별 손익 왜곡이 크지 않은 안정 범위입니다."
            )

    # 3) 미국채 10년물 금리 해석
    tnx = macro.get("us10y") or {}
    tnx_px = tnx.get("price")
    if tnx_px is not None:
        if tnx_px >= 4.5:
            comments.append(
                f"📈 **고금리 부담 ({tnx_px:.2f}%)**: 할인율 상승으로 고PER 성장주·적자 바이오에 부담이 커지며, FCF 창출력이 높은 가치주·금융주에 상대적으로 유리합니다."
            )
        elif tnx_px <= 3.8:
            comments.append(
                f"📉 **금리 안정 구간 ({tnx_px:.2f}%)**: 자금조달 부담 완화 및 성장주·바이오·IT 섹터의 밸류에이션 멀티플 확장에 우호적입니다."
            )
        else:
            comments.append(
                f"🏦 **중립 금리 구간 ({tnx_px:.2f}%)**: 금리발 급격한 밸류에이션 압박은 제한적이며, 실적 성장과 F-Score 중심의 종목 장세에 적합합니다."
            )

    # 4) WTI 유가 해석
    wti = macro.get("wti") or {}
    wti_px = wti.get("price")
    if wti_px is not None:
        if wti_px >= 85:
            comments.append(
                f"🛢️ **고유가 주의 (${wti_px:.2f})**: 에너지·정유 업종에 우호적이나, 항공·해운·석유화학 등 에너지 원가 민감 업종의 마진 압박에 유의하세요."
            )
        elif wti_px <= 65:
            comments.append(
                f"🛢️ **저유가 우호 (${wti_px:.2f})**: 제조·운송·유틸리티 업종의 원가 절감 및 수익성 개선에 긍정적입니다."
            )

    if not comments:
        comments.append("거시·시장 지표 데이터를 불러오지 못했습니다. 네트워크 연결을 확인한 뒤 다시 시도해 주세요.")
    return comments


def _fetch_macro_snapshot_uncached() -> dict[str, Any]:
    """캐시 없이 최신 거시·시장 지표를 수집해 반환한다."""
    macro = {
        "usd_krw": _build_macro_item("usd_krw", "원/달러 환율", "KRW=X", "원", "KRW=X", "USD/KRW", is_rate=False),
        "us10y": _build_macro_item("us10y", "미국채 10Y 금리", "^TNX", "%", "^TNX", "US10YT", is_rate=True),
        "wti": _build_macro_item("wti", "WTI 유가", "CL=F", "$", "CL=F", None, is_rate=False),
    }
    markets = [
        _build_market_signal("kospi", "코스피", "^KS11", "KS11"),
        _build_market_signal("kosdaq", "코스닥", "^KQ11", "KQ11"),
        _build_market_signal("nasdaq", "나스닥", "^IXIC", "IXIC"),
    ]
    snapshot: dict[str, Any] = {
        "macro": macro,
        "markets": markets,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    snapshot["insights"] = build_macro_insights(snapshot)
    return snapshot


@st.cache_data(ttl=3600, show_spinner=False)
def get_macro_snapshot() -> dict[str, Any]:
    """
    주요 거시 지표(원/달러, 미국채 10Y, WTI)와 3대 지수(코스피·코스닥·나스닥)
    월봉 10MA 시장 신호등을 1시간 캐싱해 반환한다.
    """
    return _fetch_macro_snapshot_uncached()
