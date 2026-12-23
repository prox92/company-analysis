import time
from datetime import datetime, timedelta
from typing import Any

import pandas as pd
from pykrx import stock as pykrx_stock

CACHE_TTL_SECONDS = 1800  # 30분 메모리 캐시

_MARKET_ITEM_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_KRX_SNAPSHOT_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}
_PYKRX_STATE: dict[str, Any] = {"available": None, "bday": None, "checked_ts": 0.0}


def _empty_market_data(stock_code: str = "") -> dict[str, Any]:
    return {
        "stock_code": str(stock_code).strip().zfill(6) if stock_code else "",
        "as_of_date": None,
        "close_price": None,
        "market_cap": None,
        "market_cap_eok": None,
        "shares": None,
        "avg_trading_value_20d_eok": None,
        "foreign_net_buy_20d_eok": None,
        "inst_net_buy_20d_eok": None,
        "source": None,
    }


def clear_market_cache() -> None:
    """시장 데이터 메모리 캐시를 초기화한다."""
    _MARKET_ITEM_CACHE.clear()
    _KRX_SNAPSHOT_CACHE["ts"] = 0.0
    _KRX_SNAPSHOT_CACHE["data"] = None
    _PYKRX_STATE["available"] = None
    _PYKRX_STATE["bday"] = None
    _PYKRX_STATE["checked_ts"] = 0.0


def _to_float_safe(val: Any) -> float | None:
    if val is None or pd.isna(val):
        return None
    try:
        return float(str(val).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _get_latest_business_day_pykrx() -> str | None:
    """pykrx 기준 최근 영업일(YYYYMMDD)을 조회한다. KRX 로그인 미설정 등으로 실패하면 None 반환."""
    now = time.time()
    if _PYKRX_STATE["available"] is False and (now - _PYKRX_STATE["checked_ts"] < CACHE_TTL_SECONDS):
        return None
    if _PYKRX_STATE["bday"] and (now - _PYKRX_STATE["checked_ts"] < CACHE_TTL_SECONDS):
        return _PYKRX_STATE["bday"]

    try:
        bday = pykrx_stock.get_nearest_business_day_in_a_week()
        if bday and len(str(bday)) == 8:
            _PYKRX_STATE.update({"available": True, "bday": str(bday), "checked_ts": now})
            return str(bday)
    except Exception:
        pass

    # 주말/공휴일 대비 최근 영업일(평일 최대 2회) 역탐색
    today = datetime.today()
    probed = 0
    for offset in range(0, 8):
        cand_dt = today - timedelta(days=offset)
        if cand_dt.weekday() >= 5:
            continue
        cand = cand_dt.strftime("%Y%m%d")
        probed += 1
        try:
            probe = pykrx_stock.get_market_cap_by_date(cand, cand, "005930")
            if probe is not None and not probe.empty:
                _PYKRX_STATE.update({"available": True, "bday": cand, "checked_ts": now})
                return cand
        except Exception:
            pass
        if probed >= 2:
            break

    _PYKRX_STATE.update({"available": False, "bday": None, "checked_ts": now})
    return None


def _fetch_via_pykrx(stock_code: str) -> dict[str, Any] | None:
    """pykrx.stock을 이용해 최근 영업일 기준 주가·시총·20일 거래대금·외인/기관 순매수를 조회한다."""
    bday = _get_latest_business_day_pykrx()
    if not bday:
        return None

    try:
        end_dt = datetime.strptime(bday, "%Y%m%d")
        # 공휴일/주말을 감안해 45일 구간 조회 후 최근 20영업일만 사용
        start_str = (end_dt - timedelta(days=45)).strftime("%Y%m%d")

        cap_df = pykrx_stock.get_market_cap_by_date(start_str, bday, stock_code)
        if cap_df is None or cap_df.empty:
            return None

        cap_tail = cap_df.tail(20)
        latest = cap_tail.iloc[-1]

        close_price = _to_float_safe(latest.get("종가"))
        market_cap = _to_float_safe(latest.get("시가총액"))
        shares = _to_float_safe(latest.get("상장주식수"))

        if "거래대금" in cap_tail.columns:
            avg_tv = pd.to_numeric(cap_tail["거래대금"], errors="coerce").dropna().mean()
            avg_tv_eok = round(float(avg_tv) / 1e8, 1) if pd.notna(avg_tv) else None
        else:
            avg_tv_eok = None

        foreign_eok = None
        inst_eok = None
        try:
            tv_df = pykrx_stock.get_market_trading_value_by_date(start_str, bday, stock_code)
            if tv_df is not None and not tv_df.empty:
                tv_tail = tv_df.tail(20)
                if "외국인합계" in tv_tail.columns:
                    foreign_val = pd.to_numeric(tv_tail["외국인합계"], errors="coerce").sum()
                    foreign_eok = round(float(foreign_val) / 1e8, 1)
                elif "외국인" in tv_tail.columns:
                    foreign_val = pd.to_numeric(tv_tail["외국인"], errors="coerce").sum()
                    foreign_eok = round(float(foreign_val) / 1e8, 1)

                if "기관합계" in tv_tail.columns:
                    inst_val = pd.to_numeric(tv_tail["기관합계"], errors="coerce").sum()
                    inst_eok = round(float(inst_val) / 1e8, 1)
                elif "기관" in tv_tail.columns:
                    inst_val = pd.to_numeric(tv_tail["기관"], errors="coerce").sum()
                    inst_eok = round(float(inst_val) / 1e8, 1)
        except Exception:
            pass

        return {
            "stock_code": stock_code,
            "as_of_date": bday,
            "close_price": int(round(close_price)) if close_price is not None else None,
            "market_cap": market_cap,
            "market_cap_eok": round(market_cap / 1e8, 1) if market_cap is not None else None,
            "shares": int(round(shares)) if shares is not None else None,
            "avg_trading_value_20d_eok": avg_tv_eok,
            "foreign_net_buy_20d_eok": foreign_eok,
            "inst_net_buy_20d_eok": inst_eok,
            "source": "pykrx",
        }
    except Exception:
        return None


def _get_krx_marcap_snapshot() -> dict[str, dict[str, float | None]]:
    """FinanceDataReader KRX 시가총액 스냅샷을 30분 캐싱해 종목코드 딕셔너리로 반환한다."""
    now = time.time()
    cached = _KRX_SNAPSHOT_CACHE.get("data")
    if cached is not None and (now - _KRX_SNAPSHOT_CACHE["ts"] < CACHE_TTL_SECONDS):
        return cached

    snapshot: dict[str, dict[str, float | None]] = {}
    try:
        import FinanceDataReader as fdr

        df = fdr.StockListing("KRX")
        if df is not None and not df.empty and "Code" in df.columns:
            for row in df.itertuples():
                code = str(getattr(row, "Code", "")).strip().zfill(6)
                if not code:
                    continue
                snapshot[code] = {
                    "close_price": _to_float_safe(getattr(row, "Close", None)),
                    "market_cap": _to_float_safe(getattr(row, "Marcap", None)),
                    "shares": _to_float_safe(getattr(row, "Stocks", None)),
                    "amount": _to_float_safe(getattr(row, "Amount", None)),
                }
    except Exception:
        pass

    _KRX_SNAPSHOT_CACHE["ts"] = now
    _KRX_SNAPSHOT_CACHE["data"] = snapshot
    return snapshot


def _fetch_via_fdr_fallback(stock_code: str) -> dict[str, Any] | None:
    """
    pykrx가 KRX 로그인 정책/오류로 실패할 경우 FinanceDataReader(KRX 스냅샷 + Naver 투자자별 20영업일 동향)로
    동일한 시장·유동성·수급 지표를 안전하게 보완 조회한다.
    """
    try:
        import FinanceDataReader as fdr
    except ImportError:
        return None

    snapshot = _get_krx_marcap_snapshot()
    snap = snapshot.get(stock_code, {})

    close_price = snap.get("close_price")
    market_cap = snap.get("market_cap")
    shares = snap.get("shares")
    as_of_date = None
    avg_tv_eok = None
    foreign_eok = None
    inst_eok = None

    # NAVER/INVESTORS는 최근 20영업일의 종가·거래량·기관순매매량·외국인순매매량을 1회 호출로 제공
    try:
        inv_df = fdr.SnapDataReader(f"NAVER/INVESTORS/{stock_code}")
        if inv_df is not None and not inv_df.empty:
            inv_tail = inv_df.tail(20).copy()
            last_idx = inv_tail.index[-1]
            if hasattr(last_idx, "strftime"):
                as_of_date = last_idx.strftime("%Y%m%d")
            else:
                as_of_date = str(last_idx)

            prices = pd.to_numeric(inv_tail.get("종가"), errors="coerce")
            volumes = pd.to_numeric(inv_tail.get("거래량"), errors="coerce")
            inst_qty = pd.to_numeric(inv_tail.get("기관순매매량"), errors="coerce")
            frgn_qty = pd.to_numeric(inv_tail.get("외국인순매매량"), errors="coerce")

            latest_close = prices.dropna().iloc[-1] if not prices.dropna().empty else None
            if latest_close is not None and latest_close > 0:
                close_price = float(latest_close)
                if shares is not None and shares > 0:
                    market_cap = close_price * shares

            daily_tv = (prices * volumes).dropna()
            if not daily_tv.empty:
                avg_tv_eok = round(float(daily_tv.mean()) / 1e8, 1)

            frgn_val = (frgn_qty * prices).dropna()
            if not frgn_val.empty:
                foreign_eok = round(float(frgn_val.sum()) / 1e8, 1)

            inst_val = (inst_qty * prices).dropna()
            if not inst_val.empty:
                inst_eok = round(float(inst_val.sum()) / 1e8, 1)
    except Exception:
        pass

    # 20일 거래대금이 비어 있으면 스냅샷 당일 거래대금으로 최소 폴백
    if avg_tv_eok is None and snap.get("amount") is not None:
        avg_tv_eok = round(float(snap["amount"]) / 1e8, 1)

    if close_price is None and market_cap is None and avg_tv_eok is None:
        return None

    return {
        "stock_code": stock_code,
        "as_of_date": as_of_date,
        "close_price": int(round(close_price)) if close_price is not None else None,
        "market_cap": market_cap,
        "market_cap_eok": round(market_cap / 1e8, 1) if market_cap is not None else None,
        "shares": int(round(shares)) if shares is not None else None,
        "avg_trading_value_20d_eok": avg_tv_eok,
        "foreign_net_buy_20d_eok": foreign_eok,
        "inst_net_buy_20d_eok": inst_eok,
        "source": "fdr_naver",
    }


def get_market_data(stock_code: str, force_refresh: bool = False) -> dict[str, Any]:
    """
    종목코드(6자리)의 최근 영업일 기준 시장·유동성·수급 데이터를 반환한다.
    pykrx.stock을 우선 시도하고, KRX 로그인 미설정·예외 시 FinanceDataReader/Naver로 안전하게 폴백한다.
    모든 조회가 실패하더라도 예외를 발생시키지 않고 None 필드가 채워진 딕셔너리를 반환한다.
    """
    code = str(stock_code or "").strip().zfill(6)
    if not code or code == "000000":
        return _empty_market_data(code)

    now = time.time()
    if not force_refresh and code in _MARKET_ITEM_CACHE:
        cached_ts, cached_val = _MARKET_ITEM_CACHE[code]
        if now - cached_ts < CACHE_TTL_SECONDS:
            return dict(cached_val)

    data = _fetch_via_pykrx(code)
    if data is None:
        data = _fetch_via_fdr_fallback(code)
    if data is None:
        data = _empty_market_data(code)

    _MARKET_ITEM_CACHE[code] = (now, dict(data))
    return dict(data)
