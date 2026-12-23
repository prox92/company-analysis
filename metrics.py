from typing import Any

import pandas as pd

# 표준 계정명 매핑 사전 (필요 시 여기만 추가하면 됨)
ACCOUNT_MAP = {
    "revenue": ["매출액", "영업수익", "수익(매출액)", "매출"],
    "cost_of_sales": ["매출원가"],
    "gross_profit": ["매출총이익", "매출총이익(손실)"],
    "op_income": ["영업이익", "영업이익(손실)"],
    "net_income": [
        "당기순이익",
        "당기순이익(손실)",
        "연결당기순이익",
        "지배기업의 소유주에게 귀속되는 당기순이익",
        "지배기업소유주지분 당기순이익",
    ],
    "total_assets": ["자산총계"],
    "total_liab": ["부채총계"],
    "total_equity": ["자본총계"],
    "current_assets": ["유동자산"],
    "current_liab": ["유동부채"],
    "capital_stock": ["자본금", "보통주자본금", "납입자본"],
    "ocf": ["영업활동현금흐름", "영업활동으로 인한 현금흐름", "영업활동 현금흐름", "영업활동으로인한현금흐름"],
    "ar": ["매출채권", "매출채권 및 기타유동채권", "매출채권및기타유동채권", "매출채권 및 기타채권"],
    # 1순위 업그레이드 확장 계정 (모듈 A·B + F-03 순현금)
    "capex": ["유형자산의 취득", "유형자산 취득", "무형자산의 취득", "무형자산 취득"],
    "cash": ["현금및현금성자산", "현금 및 현금성자산", "단기금융상품"],
    "interest_debt": ["단기차입금", "유동성장기부채", "장기차입금", "사채"],
    "inventory": ["재고자산"],
    "prepayments": ["선급금", "기타채권", "미수금", "기타유동채권"],
    # 2순위 업그레이드 확장 계정 (모듈 D 밸류에이션 - EBITDA 근사용 감가상각비)
    "depreciation": ["감가상각비", "유형자산감가상각비", "무형자산상각비"],
    # 3순위 업그레이드 확장 계정 (모듈 C 제약·바이오 특화 지표)
    "rnd_expense": ["연구개발비", "경상연구개발비", "연구비", "개발비(비용)", "경상개발비"],
    "dev_asset": ["개발비", "무형자산(개발비)"],
    "ebt_cont": [
        "법인세비용차감전계속사업이익",
        "법인세비용차감전순이익",
        "법인세비용차감전순이익(손실)",
        "법인세비용차감전계속사업이익(손실)",
    ],
}

# 복수 항목 합산 시 동의어 중복 집계를 방지하기 위한 구성 그룹 정의
COMPONENT_GROUPS = {
    "capex": [
        (
            ["유형자산의 취득", "유형자산 취득"],
            ["ifrs-full_PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"],
        ),
        (
            ["무형자산의 취득", "무형자산 취득"],
            ["ifrs-full_PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities"],
        ),
    ],
    "cash": [
        (
            ["현금및현금성자산", "현금 및 현금성자산"],
            ["ifrs-full_CashAndCashEquivalents", "ifrs_CashAndCashEquivalents"],
        ),
        (
            ["단기금융상품"],
            ["dart_ShortTermDepositsNotClassifiedAsCashEquivalents"],
        ),
    ],
    "interest_debt": [
        (["단기차입금"], ["dart_ShortTermBorrowings"]),
        (["유동성장기부채"], ["ifrs-full_CurrentPortionOfLongtermBorrowings", "dart_CurrentPortionOfLongTermLiabilities"]),
        (["장기차입금"], ["dart_LongTermBorrowingsGross", "dart_LongTermBorrowings"]),
        (["사채"], ["dart_BondsIssued"]),
    ],
    "prepayments": [
        (["선급금"], ["dart_ShortTermAdvancePayments"]),
        (["기타채권"], []),
        (["미수금"], ["dart_ShortTermOtherReceivables"]),
        (["기타유동채권"], []),
    ],
    "depreciation": [
        (
            ["감가상각비", "유형자산감가상각비"],
            [
                "ifrs-full_AdjustmentsForDepreciationExpense",
                "dart_DepreciationExpense",
                "ifrs-full_DepreciationExpense",
            ],
        ),
        (
            ["무형자산상각비"],
            [
                "ifrs-full_AdjustmentsForAmortisationExpense",
                "dart_AmortisationExpense",
                "ifrs-full_AmortisationExpense",
            ],
        ),
    ],
}

# Open DART 표준 XBRL 계정 ID 폴백 매핑
ACCOUNT_ID_MAP = {
    "revenue": ["ifrs-full_Revenue", "ifrs_Revenue"],
    "cost_of_sales": ["ifrs-full_CostOfSales", "ifrs_CostOfSales"],
    "gross_profit": ["ifrs-full_GrossProfit", "ifrs_GrossProfit"],
    "op_income": ["dart_OperatingIncomeLoss"],
    "net_income": [
        "ifrs-full_ProfitLoss",
        "ifrs_ProfitLoss",
        "ifrs-full_ProfitLossAttributableToOwnersOfParent",
    ],
    "total_assets": ["ifrs-full_Assets", "ifrs_Assets"],
    "total_liab": ["ifrs-full_Liabilities", "ifrs_Liabilities"],
    "total_equity": ["ifrs-full_Equity", "ifrs_Equity"],
    "current_assets": ["ifrs-full_CurrentAssets", "ifrs_CurrentAssets"],
    "current_liab": ["ifrs-full_CurrentLiabilities", "ifrs_CurrentLiabilities"],
    "capital_stock": ["ifrs-full_IssuedCapital", "ifrs_IssuedCapital"],
    "ocf": [
        "ifrs-full_CashFlowsFromUsedInOperatingActivities",
        "ifrs_CashFlowsFromUsedInOperatingActivities",
    ],
    "ar": ["ifrs-full_TradeAndOtherCurrentReceivables", "dart_ShortTermTradeReceivable"],
    "inventory": ["ifrs-full_Inventories", "ifrs_Inventories"],
    "rnd_expense": [
        "dart_ResearchAndDevelopmentExpenses",
        "dart_OrdinaryDevelopmentExpenses",
        "ifrs-full_ResearchAndDevelopmentExpense",
    ],
    "dev_asset": ["dart_DevelopmentCosts", "ifrs-full_DevelopmentCosts"],
    "ebt_cont": ["ifrs-full_ProfitLossBeforeTax", "ifrs_ProfitLossBeforeTax"],
}


def _to_float(val: Any) -> float | None:
    if pd.isna(val) or str(val).strip() in ("", "-"):
        return None
    try:
        return float(str(val).replace(",", "").strip())
    except ValueError:
        return None


def _safe_div(num: float | None, denom: float | None, require_positive_denom: bool = False) -> float | None:
    if num is None or denom is None or denom == 0:
        return None
    if require_positive_denom and denom <= 0:
        return None
    return num / denom


def _find_account_match(
    df: pd.DataFrame,
    sj_div: str,
    keys: list[str],
    col: str = "thstrm_amount",
    account_ids: list[str] | None = None,
    exclude_indices: set[Any] | None = None,
) -> tuple[float | None, Any]:
    """재무제표 구분과 계정명·계정ID 목록으로 금액과 해당 행 인덱스를 추출한다."""
    if df.empty or "sj_div" not in df.columns or "account_nm" not in df.columns or col not in df.columns:
        return None, None

    excluded = exclude_indices or set()
    target_divs = ["IS", "CIS"] if sj_div == "IS" else [sj_div]

    for div in target_divs:
        sub = df[df["sj_div"] == div]
        if sub.empty:
            continue

        acct_names = sub["account_nm"].astype(str).str.strip()
        # 1) 정확 계정명 일치
        for name in keys:
            matched = sub[acct_names == name]
            for idx, row in matched.iterrows():
                if idx in excluded:
                    continue
                val = _to_float(row.get(col))
                if val is not None:
                    return val, idx

        # 2) 공백 제거 계정명 일치
        acct_names_compact = acct_names.str.replace(r"\s+", "", regex=True)
        for name in keys:
            compact_name = "".join(name.split())
            matched = sub[acct_names_compact == compact_name]
            for idx, row in matched.iterrows():
                if idx in excluded:
                    continue
                val = _to_float(row.get(col))
                if val is not None:
                    return val, idx

        # 3) XBRL 표준 account_id 폴백
        if account_ids and "account_id" in sub.columns:
            acct_ids = sub["account_id"].astype(str).str.strip()
            for aid in account_ids:
                matched = sub[acct_ids == aid]
                for idx, row in matched.iterrows():
                    if idx in excluded:
                        continue
                    val = _to_float(row.get(col))
                    if val is not None:
                        return val, idx

    return None, None


def get_account_value(
    df: pd.DataFrame,
    sj_div: str,
    keys: list[str],
    col: str = "thstrm_amount",
    account_ids: list[str] | None = None,
) -> float | None:
    """재무제표 구분(sj_div: IS/CIS/BS/CF)과 표준 계정명·계정ID 목록으로 금액 추출"""
    val, _ = _find_account_match(df, sj_div, keys, col=col, account_ids=account_ids)
    return val


def get_component_sum(
    df: pd.DataFrame,
    sj_div: str,
    group_key: str,
    col: str = "thstrm_amount",
    take_abs: bool = False,
) -> float | None:
    """복수 구성 계정(예: CAPEX, 현금성자산, 이자발생부채, 선급금·기타채권)을 중복 없이 합산한다."""
    groups = COMPONENT_GROUPS.get(group_key, [])
    if df.empty or not groups:
        return None

    seen_indices: set[Any] = set()
    values: list[float] = []
    for names, aids in groups:
        val, idx = _find_account_match(
            df,
            sj_div=sj_div,
            keys=names,
            col=col,
            account_ids=aids,
            exclude_indices=seen_indices,
        )
        if val is not None:
            seen_indices.add(idx)
            values.append(abs(val) if take_abs else val)

    if not values:
        return None
    return float(sum(values))


def _extract_statement_values(df_fs: pd.DataFrame) -> dict[str, float | None]:
    """당기(thstrm) 및 전기(frmtrm) 주요 계정 금액을 한 번에 추출한다."""

    def pick(sj_div: str, key: str, col: str) -> float | None:
        return get_account_value(
            df_fs,
            sj_div,
            ACCOUNT_MAP[key],
            col=col,
            account_ids=ACCOUNT_ID_MAP.get(key),
        )

    rev = pick("IS", "revenue", "thstrm_amount")
    cogs = pick("IS", "cost_of_sales", "thstrm_amount")
    gp = pick("IS", "gross_profit", "thstrm_amount")
    if gp is None and rev is not None and cogs is not None:
        gp = rev - cogs

    prev_rev = pick("IS", "revenue", "frmtrm_amount")
    prev_cogs = pick("IS", "cost_of_sales", "frmtrm_amount")
    prev_gp = pick("IS", "gross_profit", "frmtrm_amount")
    if prev_gp is None and prev_rev is not None and prev_cogs is not None:
        prev_gp = prev_rev - prev_cogs

    assets = pick("BS", "total_assets", "thstrm_amount")
    liab = pick("BS", "total_liab", "thstrm_amount")

    # 확장 계정 추출 (CAPEX, 현금·단기금융상품, 이자발생부채, 재고자산, 선급금·기타채권)
    capex = get_component_sum(df_fs, "CF", "capex", col="thstrm_amount", take_abs=True)
    cash_total = get_component_sum(df_fs, "BS", "cash", col="thstrm_amount", take_abs=False)
    interest_debt = get_component_sum(df_fs, "BS", "interest_debt", col="thstrm_amount", take_abs=False)
    # 유효한 재무상태표(BS)에 현금 항목이 존재하나 차입금/사채 계정이 전혀 없는 무차입 기업은 0 처리
    if interest_debt is None and cash_total is not None and (assets is not None or liab is not None):
        interest_debt = 0.0

    inventory = pick("BS", "inventory", "thstrm_amount")
    prev_inventory = pick("BS", "inventory", "frmtrm_amount")
    prepayments = get_component_sum(df_fs, "BS", "prepayments", col="thstrm_amount", take_abs=False)
    # 감가상각비는 현금흐름표(CF) 조정항목을 우선 추출하고, 없으면 손익계산서(IS)에서 보조 추출
    depreciation = get_component_sum(df_fs, "CF", "depreciation", col="thstrm_amount", take_abs=True)
    if depreciation is None:
        depreciation = get_component_sum(df_fs, "IS", "depreciation", col="thstrm_amount", take_abs=True)

    return {
        # 당기
        "rev": rev,
        "gp": gp,
        "op": pick("IS", "op_income", "thstrm_amount"),
        "ni": pick("IS", "net_income", "thstrm_amount"),
        "assets": assets,
        "liab": liab,
        "eq": pick("BS", "total_equity", "thstrm_amount"),
        "c_assets": pick("BS", "current_assets", "thstrm_amount"),
        "c_liab": pick("BS", "current_liab", "thstrm_amount"),
        "capital_stock": pick("BS", "capital_stock", "thstrm_amount"),
        "ocf": pick("CF", "ocf", "thstrm_amount"),
        "ar": pick("BS", "ar", "thstrm_amount"),
        "capex": capex,
        "cash_total": cash_total,
        "interest_debt": interest_debt,
        "inventory": inventory,
        "prepayments": prepayments,
        "depreciation": depreciation,
        # 전기
        "prev_rev": prev_rev,
        "prev_gp": prev_gp,
        "prev_ni": pick("IS", "net_income", "frmtrm_amount"),
        "prev_assets": pick("BS", "total_assets", "frmtrm_amount"),
        "prev_liab": pick("BS", "total_liab", "frmtrm_amount"),
        "prev_eq": pick("BS", "total_equity", "frmtrm_amount"),
        "prev_c_assets": pick("BS", "current_assets", "frmtrm_amount"),
        "prev_c_liab": pick("BS", "current_liab", "frmtrm_amount"),
        "prev_capital_stock": pick("BS", "capital_stock", "frmtrm_amount"),
        "prev_ar": pick("BS", "ar", "frmtrm_amount"),
        "prev_inventory": prev_inventory,
    }


def _build_piotroski_f_score(v: dict[str, float | None]) -> dict[str, Any]:
    """추출된 재무 값으로부터 Piotroski F-Score (9점 만점) 및 항목별 근거를 계산한다."""
    roa = _safe_div(v["ni"], v["assets"], require_positive_denom=True)
    prev_roa = _safe_div(v["prev_ni"], v["prev_assets"], require_positive_denom=True)

    debt_ratio = _safe_div(v["liab"], v["eq"], require_positive_denom=True)
    prev_debt_ratio = _safe_div(v["prev_liab"], v["prev_eq"], require_positive_denom=True)

    curr_ratio = _safe_div(v["c_assets"], v["c_liab"], require_positive_denom=True)
    prev_curr_ratio = _safe_div(v["prev_c_assets"], v["prev_c_liab"], require_positive_denom=True)

    gpm = _safe_div(v["gp"], v["rev"], require_positive_denom=True)
    prev_gpm = _safe_div(v["prev_gp"], v["prev_rev"], require_positive_denom=True)

    asset_turnover = _safe_div(v["rev"], v["assets"], require_positive_denom=True)
    prev_asset_turnover = _safe_div(v["prev_rev"], v["prev_assets"], require_positive_denom=True)

    def make_item(num: int, label: str, passed: bool | None, detail: str) -> dict[str, Any]:
        if passed is None:
            return {"번호": num, "항목": label, "판정": "계산불가", "점수": None, "근거": detail}
        return {
            "번호": num,
            "항목": label,
            "판정": "통과" if passed else "미달",
            "점수": 1 if passed else 0,
            "근거": detail,
        }

    items = [
        make_item(
            1,
            "ROA > 0",
            (roa > 0) if roa is not None else None,
            f"당기 ROA {roa * 100:.2f}%" if roa is not None else "순이익 또는 자산총계 부족",
        ),
        make_item(
            2,
            "OCF > 0",
            (v["ocf"] > 0) if v["ocf"] is not None else None,
            f"당기 OCF {v['ocf'] / 1e8:,.1f}억원" if v["ocf"] is not None else "영업활동현금흐름 부족",
        ),
        make_item(
            3,
            "ROA 증가",
            (roa > prev_roa) if (roa is not None and prev_roa is not None) else None,
            f"{prev_roa * 100:.2f}% → {roa * 100:.2f}%"
            if (roa is not None and prev_roa is not None)
            else "당기 또는 전기 ROA 계산불가",
        ),
        make_item(
            4,
            "OCF > 당기순이익",
            (v["ocf"] > v["ni"]) if (v["ocf"] is not None and v["ni"] is not None) else None,
            f"OCF {v['ocf'] / 1e8:,.1f}억 vs 순이익 {v['ni'] / 1e8:,.1f}억"
            if (v["ocf"] is not None and v["ni"] is not None)
            else "OCF 또는 당기순이익 부족",
        ),
        make_item(
            5,
            "부채비율 감소",
            (debt_ratio < prev_debt_ratio)
            if (debt_ratio is not None and prev_debt_ratio is not None)
            else None,
            f"{prev_debt_ratio * 100:.1f}% → {debt_ratio * 100:.1f}%"
            if (debt_ratio is not None and prev_debt_ratio is not None)
            else "당기 또는 전기 부채비율 계산불가",
        ),
        make_item(
            6,
            "유동비율 증가",
            (curr_ratio > prev_curr_ratio)
            if (curr_ratio is not None and prev_curr_ratio is not None)
            else None,
            f"{prev_curr_ratio * 100:.1f}% → {curr_ratio * 100:.1f}%"
            if (curr_ratio is not None and prev_curr_ratio is not None)
            else "당기 또는 전기 유동비율 계산불가",
        ),
        make_item(
            7,
            "유상증자 미발생 (자본금 비증가)",
            (v["capital_stock"] <= v["prev_capital_stock"])
            if (v["capital_stock"] is not None and v["prev_capital_stock"] is not None)
            else None,
            f"자본금 {v['prev_capital_stock'] / 1e8:,.1f}억 → {v['capital_stock'] / 1e8:,.1f}억"
            if (v["capital_stock"] is not None and v["prev_capital_stock"] is not None)
            else "당기 또는 전기 자본금 부족",
        ),
        make_item(
            8,
            "매출총이익률(GPM) 개선",
            (gpm > prev_gpm) if (gpm is not None and prev_gpm is not None) else None,
            f"{prev_gpm * 100:.2f}% → {gpm * 100:.2f}%"
            if (gpm is not None and prev_gpm is not None)
            else "매출총이익 또는 매출액 부족",
        ),
        make_item(
            9,
            "자산회전율 개선",
            (asset_turnover > prev_asset_turnover)
            if (asset_turnover is not None and prev_asset_turnover is not None)
            else None,
            f"{prev_asset_turnover:.2f}회 → {asset_turnover:.2f}회"
            if (asset_turnover is not None and prev_asset_turnover is not None)
            else "매출액 또는 자산총계 부족",
        ),
    ]

    valid_scores = [item["점수"] for item in items if item["점수"] is not None]
    total_score = int(sum(valid_scores)) if valid_scores else None
    return {
        "score": total_score,
        "possible": len(valid_scores),
        "items": items,
    }


def calculate_f_score_details(df_fs: pd.DataFrame) -> dict[str, Any]:
    """특정 종목 상세 분석용 Piotroski F-Score 9개 항목 세부 결과 반환"""
    if df_fs.empty:
        return {"score": None, "possible": 0, "items": []}
    values = _extract_statement_values(df_fs)
    return _build_piotroski_f_score(values)


def calculate_basic_metrics(df_fs: pd.DataFrame) -> dict[str, Any]:
    """당기(thstrm) 및 전기(frmtrm) 재무제표로 핵심 퀄리티·리스크 지표 및 Piotroski F-Score 계산"""
    if df_fs.empty:
        return {}

    v = _extract_statement_values(df_fs)

    rev = v["rev"]
    gp = v["gp"]
    op = v["op"]
    ni = v["ni"]
    assets = v["assets"]
    liab = v["liab"]
    eq = v["eq"]
    c_assets = v["c_assets"]
    c_liab = v["c_liab"]
    ocf = v["ocf"]
    ar = v["ar"]
    capex = v["capex"]
    cash_total = v["cash_total"]
    interest_debt = v["interest_debt"]
    inventory = v["inventory"]
    prepayments = v["prepayments"]

    prev_rev = v["prev_rev"]
    prev_ni = v["prev_ni"]
    prev_ar = v["prev_ar"]
    prev_assets = v["prev_assets"]
    prev_eq = v["prev_eq"]
    prev_inventory = v["prev_inventory"]

    # 기존 핵심 지표 계산
    rev_growth = (
        (rev - prev_rev) / abs(prev_rev) * 100
        if rev is not None and prev_rev is not None and prev_rev != 0
        else None
    )
    opm = op / rev * 100 if op is not None and rev is not None and rev != 0 else None
    roe = ni / eq * 100 if ni is not None and eq is not None and eq > 0 else None
    prev_roe = prev_ni / prev_eq * 100 if prev_ni is not None and prev_eq is not None and prev_eq > 0 else None
    gpa = gp / assets * 100 if gp is not None and assets is not None and assets > 0 else None
    debt_ratio = liab / eq * 100 if liab is not None and eq is not None and eq > 0 else None
    curr_ratio = c_assets / c_liab * 100 if c_assets is not None and c_liab is not None and c_liab > 0 else None
    asset_growth = (
        (assets - prev_assets) / prev_assets * 100
        if assets is not None and prev_assets is not None and prev_assets > 0
        else None
    )

    # 1순위 업그레이드 신규 지표 계산 (모듈 A·B + F-03 순현금)
    # G-07: FCF = OCF - |CAPEX|
    fcf = (ocf - capex) if (ocf is not None and capex is not None) else None
    # G-13: RMW = 영업이익 / 자기자본 * 100
    rmw = (op / eq * 100) if (op is not None and eq is not None and eq > 0) else None
    # F-03: 순현금 = 현금및현금성자산 + 단기금융상품 - 이자발생부채
    net_cash = (cash_total - interest_debt) if (cash_total is not None and interest_debt is not None) else None
    # R-04: 발생액비율 = (당기순이익 - OCF) / 평균총자산 * 100
    avg_assets = (
        (assets + prev_assets) / 2
        if (assets is not None and prev_assets is not None)
        else assets
    )
    accrual_ratio = (
        (ni - ocf) / avg_assets * 100
        if (ni is not None and ocf is not None and avg_assets is not None and avg_assets > 0)
        else None
    )
    # R-06: 재고자산증가율
    inv_growth = (
        (inventory - prev_inventory) / prev_inventory * 100
        if (inventory is not None and prev_inventory is not None and prev_inventory > 0)
        else None
    )
    # R-07: 선급금비중 = 선급금·기타채권 합계 / 자산총계 * 100
    prepayments_ratio = (
        prepayments / assets * 100
        if (prepayments is not None and assets is not None and assets > 0)
        else None
    )

    # Piotroski F-Score 계산
    f_result = _build_piotroski_f_score(v)
    f_score = f_result["score"]
    f_possible = f_result["possible"]

    # Red Flag (회계·재무 리스크 신호)
    ar_growth = (
        (ar - prev_ar) / prev_ar * 100
        if ar is not None and prev_ar is not None and prev_ar > 0
        else None
    )
    red_flags = []
    if op is not None and ni is not None and (op < 0 and ni > 0):
        red_flags.append("영업적자·순이익흑자(일회성 의심)")
    if ni is not None and ocf is not None and (ni > 0 and ocf < 0):
        red_flags.append("순이익흑자·OCF마이너스")
    if ar_growth is not None and rev_growth is not None and (ar_growth - rev_growth > 15):
        red_flags.append("매출채권 급증(밀어내기 주의)")
    if accrual_ratio is not None and accrual_ratio > 10:
        red_flags.append("발생액 과다(장부상 이익 주의)")
    if inv_growth is not None and rev_growth is not None and (inv_growth - rev_growth > 15):
        red_flags.append("재고 급증(적체·충당금 주의)")
    if (
        eq is not None
        and prev_eq is not None
        and eq < prev_eq
        and roe is not None
        and prev_roe is not None
        and roe > prev_roe
    ):
        red_flags.append("자본감소형 ROE 착시")
    if net_cash is not None and net_cash < 0 and debt_ratio is not None and debt_ratio > 200:
        red_flags.append("고부채·순차입금 주의")

    # 유효한 정량 지표가 하나도 없는 비표준 보고서(특수법인 등)는 제외
    numeric_values = [
        rev_growth,
        opm,
        roe,
        gpa,
        rmw,
        debt_ratio,
        curr_ratio,
        asset_growth,
        ocf,
        fcf,
        net_cash,
        accrual_ratio,
        inv_growth,
        prepayments_ratio,
        f_score,
    ]
    if all(val is None for val in numeric_values):
        return {}

    return {
        "F-Score": f_score,
        "F-Score(평가항목)": f"{f_score}/{f_possible}" if f_score is not None else "평가불가",
        "매출성장률(%)": round(rev_growth, 1) if rev_growth is not None else None,
        "영업이익률(%)": round(opm, 1) if opm is not None else None,
        "ROE(%)": round(roe, 1) if roe is not None else None,
        "GP/A(%)": round(gpa, 1) if gpa is not None else None,
        "RMW(%)": round(rmw, 1) if rmw is not None else None,
        "부채비율(%)": round(debt_ratio, 1) if debt_ratio is not None else None,
        "유동비율(%)": round(curr_ratio, 1) if curr_ratio is not None else None,
        "총자산증가율_CMA(%)": round(asset_growth, 1) if asset_growth is not None else None,
        "OCF(억원)": round(ocf / 1e8, 1) if ocf is not None else None,
        "FCF(억원)": round(fcf / 1e8, 1) if fcf is not None else None,
        "순현금(억원)": round(net_cash / 1e8, 1) if net_cash is not None else None,
        "발생액비율(%)": round(accrual_ratio, 1) if accrual_ratio is not None else None,
        "재고자산증가율(%)": round(inv_growth, 1) if inv_growth is not None else None,
        "선급금비중(%)": round(prepayments_ratio, 1) if prepayments_ratio is not None else None,
        "경고신호": ", ".join(red_flags) if red_flags else "양호",
    }


def compute_rim_valuation(
    equity: float | None,
    roe_pct: float | None,
    shares: int | float | None,
    close_price: int | float | None,
    required_return: float = 8.0,
    omega: float = 0.8,
) -> tuple[int | None, float | None]:
    """
    S-RIM(잔여이익모형, 초과이익 지속계수 ω=0.8 적용) 적정주가 및 안전마진(%)을 계산한다.

    계산식:
      - r = required_return / 100
      - 적정 시가총액 = max(0, 자기자본 + (자기자본 * (ROE/100 - r) * ω) / (r + 1 - ω))
      - RIM 적정주가(원) = 적정 시가총액 / 상장주식수
      - 안전마진(%) = (RIM 적정주가 - 현재가) / RIM 적정주가 * 100
    """
    if (
        equity is None
        or equity <= 0
        or roe_pct is None
        or shares is None
        or shares <= 0
        or required_return <= 0
    ):
        return None, None

    r = required_return / 100.0
    denom = r - omega + 1.0
    if denom <= 0:
        return None, None

    excess_return = (roe_pct / 100.0) - r
    fair_mcap = equity + (equity * excess_return * omega) / denom
    # 적정 시가총액 음수 방지 하한 처리
    fair_mcap = max(0.0, fair_mcap)

    rim_price = fair_mcap / float(shares)
    rim_price_int = int(round(rim_price))

    margin_of_safety = None
    if rim_price > 0 and close_price is not None and close_price > 0:
        margin_of_safety = round((rim_price - float(close_price)) / rim_price * 100.0, 1)

    return rim_price_int, margin_of_safety


def calculate_valuation_metrics(
    df_fs: pd.DataFrame,
    market_info: dict[str, Any] | None,
    required_return: float = 8.0,
) -> dict[str, Any]:
    """
    DART 재무제표와 시장 데이터(시가총액·현재가·상장주식수·거래대금·수급)를 결합해
    모듈 D 밸류에이션(PER, PBR, P/CF, EV/EBITDA, RIM 적정주가·안전마진)과
    모듈 I 유동성·수급 지표를 계산한다.
    """
    info = market_info or {}
    close_price = info.get("close_price")
    market_cap = info.get("market_cap")
    market_cap_eok = info.get("market_cap_eok")
    shares = info.get("shares")
    avg_tv_20d = info.get("avg_trading_value_20d_eok")
    foreign_20d = info.get("foreign_net_buy_20d_eok")
    inst_20d = info.get("inst_net_buy_20d_eok")

    v = _extract_statement_values(df_fs) if (df_fs is not None and not df_fs.empty) else {}
    op = v.get("op")
    ni = v.get("ni")
    eq = v.get("eq")
    ocf = v.get("ocf")
    cash_total = v.get("cash_total")
    interest_debt = v.get("interest_debt")
    depreciation = v.get("depreciation")

    net_cash = (
        (cash_total - interest_debt)
        if (cash_total is not None and interest_debt is not None)
        else None
    )

    # EBITDA = 영업이익 + 감가상각비 (감가상각비 미추출 시 영업이익으로 보수적 근사)
    if op is not None and depreciation is not None:
        ebitda = op + depreciation
    elif op is not None:
        ebitda = op
    else:
        ebitda = None

    has_mcap = market_cap is not None and market_cap > 0

    per = round(market_cap / ni, 2) if (has_mcap and ni is not None and ni > 0) else None
    pbr = round(market_cap / eq, 2) if (has_mcap and eq is not None and eq > 0) else None
    pcf = round(market_cap / ocf, 2) if (has_mcap and ocf is not None and ocf > 0) else None

    ev = (market_cap - net_cash) if (has_mcap and net_cash is not None) else None
    ev_ebitda = (
        round(ev / ebitda, 2) if (ev is not None and ebitda is not None and ebitda > 0) else None
    )

    roe_pct = (ni / eq * 100.0) if (ni is not None and eq is not None and eq > 0) else None
    rim_price, margin_of_safety = compute_rim_valuation(
        equity=eq,
        roe_pct=roe_pct,
        shares=shares,
        close_price=close_price,
        required_return=required_return,
    )

    return {
        "현재가": close_price,
        "시총(억원)": market_cap_eok,
        "PER": per,
        "PBR": pbr,
        "P/CF": pcf,
        "EV/EBITDA": ev_ebitda,
        "RIM적정주가": rim_price,
        "안전마진(%)": margin_of_safety,
        "20일일평균거래대금(억)": avg_tv_20d,
        "외인순매수20일(억)": foreign_20d,
        "기관순매수20일(억)": inst_20d,
        # 사이드바 요구수익률(r) 변경 시 즉시 재계산하기 위한 내부 메타데이터 (표시/CSV 시 제외)
        "_rim_equity": eq,
        "_rim_roe": roe_pct,
        "_rim_shares": shares,
        "_rim_close": close_price,
    }


def calculate_bio_metrics(
    df_fs_cfs: pd.DataFrame | None,
    df_fs_ofs: pd.DataFrame | None = None,
) -> dict[str, Any]:
    """
    제약·바이오 특화 지표(모듈 C) 및 전용 경고신호를 계산한다.
    - 법차손 비율(B-04)과 연 매출 30억 요건(B-05)은 코스닥 상장 규정상 별도(OFS) 재무제표를 우선 적용하고,
      OFS가 없을 때만 연결(CFS)로 보조 계산한다.
    - 개발비 자산화 비중(B-01)과 Cash Runway(B-03)는 연결(CFS)을 우선하고 없으면 별도(OFS)를 사용한다.
    """
    has_cfs = df_fs_cfs is not None and not df_fs_cfs.empty
    has_ofs = df_fs_ofs is not None and not df_fs_ofs.empty

    if not has_cfs and not has_ofs:
        return {
            "개발비자산화(%)": None,
            "Cash_Runway(년)": None,
            "법차손비율(%)": None,
            "매출30억요건": None,
            "바이오경고신호": "양호",
            "_bio_flags_list": [],
            "_bio_stat_basis": "",
        }

    # 일반 재무 분석 기준(CFS 우선, 없으면 OFS)
    primary_df = df_fs_cfs if has_cfs else df_fs_ofs
    secondary_df = df_fs_ofs if (has_cfs and has_ofs) else None

    # 코스닥 상장 유지 요건(법차손, 매출 30억)은 별도(OFS) 우선, 없으면 CFS 보조
    stat_df = df_fs_ofs if has_ofs else df_fs_cfs
    stat_basis = "별도(OFS)" if has_ofs else "연결(CFS)"

    def pick_with_fallback(sj_div: str, key: str, col: str = "thstrm_amount") -> float | None:
        val = get_account_value(
            primary_df,
            sj_div,
            ACCOUNT_MAP[key],
            col=col,
            account_ids=ACCOUNT_ID_MAP.get(key),
        )
        if val is None and secondary_df is not None:
            val = get_account_value(
                secondary_df,
                sj_div,
                ACCOUNT_MAP[key],
                col=col,
                account_ids=ACCOUNT_ID_MAP.get(key),
            )
        return val

    # 1) B-01: 개발비 자산화 비중(%)
    rnd_exp = pick_with_fallback("IS", "rnd_expense", "thstrm_amount")
    dev_curr = pick_with_fallback("BS", "dev_asset", "thstrm_amount")
    dev_prev = pick_with_fallback("BS", "dev_asset", "frmtrm_amount")
    primary_assets = pick_with_fallback("BS", "total_assets", "thstrm_amount")

    dev_inc: float | None = None
    if dev_curr is not None and dev_prev is not None:
        diff = dev_curr - dev_prev
        # 전기 대비 개발비 감소는 손상차손·상각 등으로 보고 신규 자산화 0.0 처리
        dev_inc = 0.0 if diff < 0 else diff
    elif dev_curr is not None:
        dev_inc = max(0.0, dev_curr)

    dev_cap_ratio: float | None = None
    if rnd_exp is not None:
        rnd_cost = abs(rnd_exp)
        if dev_inc is not None:
            denom = rnd_cost + dev_inc
            if denom > 0:
                dev_cap_ratio = round(dev_inc / denom * 100.0, 1)
        elif rnd_cost > 0 and primary_assets is not None:
            # 경상연구개발비는 있으나 재무상태표에 개발비(무형자산) 계정이 없으면 전액 비용 처리(0.0%)로 판단
            dev_cap_ratio = 0.0

    # 2) B-03: Cash Runway(년) = (현금및현금성자산 + 단기금융상품) / abs(OCF)
    cash_total = get_component_sum(primary_df, "BS", "cash", col="thstrm_amount", take_abs=False)
    if cash_total is None and secondary_df is not None:
        cash_total = get_component_sum(secondary_df, "BS", "cash", col="thstrm_amount", take_abs=False)
    ocf = pick_with_fallback("CF", "ocf", "thstrm_amount")

    cash_runway: float | str | None = None
    if ocf is not None:
        if ocf >= 0:
            cash_runway = "흑자(안전)"
        elif cash_total is not None and cash_total >= 0:
            cash_runway = round(cash_total / abs(ocf), 2)

    # 3) B-04: 법차손 비율(%) = abs(법인세비용차감전계속사업손실) / 자기자본 * 100 (별도 기준 우선)
    ebt_cont = get_account_value(
        stat_df,
        "IS",
        ACCOUNT_MAP["ebt_cont"],
        col="thstrm_amount",
        account_ids=ACCOUNT_ID_MAP.get("ebt_cont"),
    )
    stat_eq = get_account_value(
        stat_df,
        "BS",
        ACCOUNT_MAP["total_equity"],
        col="thstrm_amount",
        account_ids=ACCOUNT_ID_MAP.get("total_equity"),
    )

    ebt_loss_ratio: float | None = None
    if ebt_cont is not None:
        if ebt_cont >= 0:
            ebt_loss_ratio = 0.0
        elif stat_eq is not None and stat_eq > 0:
            ebt_loss_ratio = round(abs(ebt_cont) / stat_eq * 100.0, 1)

    # 4) B-05: 연 매출 30억 미만 여부 (별도 기준 우선)
    stat_rev = get_account_value(
        stat_df,
        "IS",
        ACCOUNT_MAP["revenue"],
        col="thstrm_amount",
        account_ids=ACCOUNT_ID_MAP.get("revenue"),
    )
    rev_30b_status: str | None = None
    if stat_rev is not None:
        rev_30b_status = "미달(주의)" if stat_rev < 30e8 else "충족"

    # 제약·바이오 전용 경고신호(Red Flag) 판별
    bio_flags: list[str] = []
    if isinstance(dev_cap_ratio, (int, float)) and dev_cap_ratio > 30:
        bio_flags.append("개발비 자산화 과다 주의")
    if isinstance(cash_runway, (int, float)) and cash_runway < 1.5:
        bio_flags.append("Cash Runway 1.5년 미만(증자·CB 주의)")
    if isinstance(ebt_loss_ratio, (int, float)) and ebt_loss_ratio >= 50:
        bio_flags.append("법차손 50% 초과(관리종목 리스크)")
    if rev_30b_status == "미달(주의)":
        bio_flags.append("연 매출 30억 미만(관리종목 리스크)")

    return {
        "개발비자산화(%)": dev_cap_ratio,
        "Cash_Runway(년)": cash_runway,
        "법차손비율(%)": ebt_loss_ratio,
        "매출30억요건": rev_30b_status,
        "바이오경고신호": ", ".join(bio_flags) if bio_flags else "양호",
        "_bio_flags_list": bio_flags,
        "_bio_stat_basis": stat_basis,
    }


_HIGH_RISK_FLAG_PATTERNS = (
    "법차손 50% 초과",
    "연 매출 30억 미만",
    "관리종목 리스크",
    "고부채·순차입금 주의",
    "Cash Runway 1.5년 미만",
)


def _split_flags(flag_text: Any) -> list[str]:
    text = str(flag_text or "").strip()
    if not text or text == "양호":
        return []
    cleaned = text.replace("🟢", "").replace("⚠️", "").strip()
    if not cleaned or cleaned == "양호":
        return []
    return [part.strip() for part in cleaned.split(",") if part.strip()]


def calculate_total_score(
    basic_metrics: dict[str, Any] | None,
    valuation_metrics: dict[str, Any] | None = None,
    bio_metrics: dict[str, Any] | None = None,
    is_listed: bool = True,
) -> dict[str, Any]:
    """
    재무 퀄리티·안정성·밸류에이션·유동성 지표를 종합해 100점 만점 종합점수, 등급(S/A/B/C), 판정을 산출한다.
    결측값(None)은 불필요한 감점 대신 중립 중간 점수로 안전하게 처리한다.

    배점 체계 (상장사 100점 / 비상장사는 65점 재무 영역을 100점 비율 환산):
      1) 퀄리티·수익성 (40점): F-Score(20) + GP/A(10) + RMW(5) + FCF>0(5)
      2) 재무안정성·회계 리스크 (25점): 기본 25점에서 고부채/순차입/발생액과다/경고신호별 -5점 (하한 0)
      3) 밸류에이션·안전마진 (25점, 상장사): 안전마진 +30% 이상 25점, 0~30% 15~25점, -20~0% 5~15점, -20% 이하 0점
      4) 유동성·수급 (10점, 상장사): 20일 거래대금(5) + 외인순매수>0(2.5) + 기관순매수>0(2.5)
    """
    basic = basic_metrics or {}
    val = valuation_metrics or {}
    bio = bio_metrics or {}

    # 1) 퀄리티·수익성 (40점)
    f_score = basic.get("F-Score")
    if f_score is not None and not pd.isna(f_score):
        f_pts = max(0.0, min(20.0, (float(f_score) / 9.0) * 20.0))
    else:
        f_pts = 10.0  # 결측 시 중립 중간 점수

    gpa = basic.get("GP/A(%)")
    if gpa is not None and not pd.isna(gpa):
        gpa_val = float(gpa)
        gpa_pts = 10.0 if gpa_val >= 30.0 else (0.0 if gpa_val <= 0.0 else (gpa_val / 30.0) * 10.0)
    else:
        gpa_pts = 5.0

    rmw = basic.get("RMW(%)")
    if rmw is not None and not pd.isna(rmw):
        rmw_val = float(rmw)
        rmw_pts = 5.0 if rmw_val >= 15.0 else (0.0 if rmw_val <= 0.0 else (rmw_val / 15.0) * 5.0)
    else:
        rmw_pts = 2.5

    fcf = basic.get("FCF(억원)")
    if fcf is not None and not pd.isna(fcf):
        fcf_pts = 5.0 if float(fcf) > 0 else 0.0
    else:
        fcf_pts = 2.5

    quality_score = min(40.0, f_pts + gpa_pts + rmw_pts + fcf_pts)

    # 2) 재무안정성·회계 리스크 (25점)
    stability_score = 25.0
    debt_ratio = basic.get("부채비율(%)")
    if debt_ratio is not None and not pd.isna(debt_ratio) and float(debt_ratio) > 200.0:
        stability_score -= 5.0

    net_cash = basic.get("순현금(억원)")
    if net_cash is not None and not pd.isna(net_cash) and float(net_cash) < 0.0:
        stability_score -= 5.0

    accrual_ratio = basic.get("발생액비율(%)")
    if accrual_ratio is not None and not pd.isna(accrual_ratio) and float(accrual_ratio) > 10.0:
        stability_score -= 5.0

    flags: list[str] = []
    for item in _split_flags(basic.get("경고신호")):
        if item not in flags:
            flags.append(item)
    for item in (bio.get("_bio_flags_list") or _split_flags(bio.get("바이오경고신호"))):
        if item not in flags:
            flags.append(item)

    if flags:
        stability_score -= 5.0 * len(flags)
    stability_score = max(0.0, stability_score)

    # 3) 밸류에이션·안전마진 (25점) & 4) 유동성·수급 (10점)
    if is_listed:
        mos = val.get("안전마진(%)")
        if mos is None or pd.isna(mos):
            valuation_score = 12.5
        else:
            mos_val = float(mos)
            if mos_val >= 30.0:
                valuation_score = 25.0
            elif mos_val >= 0.0:
                valuation_score = 15.0 + (mos_val / 30.0) * 10.0
            elif mos_val >= -20.0:
                valuation_score = 5.0 + ((mos_val + 20.0) / 20.0) * 10.0
            else:
                valuation_score = 0.0

        avg_tv = val.get("20일일평균거래대금(억)")
        if avg_tv is None or pd.isna(avg_tv):
            tv_pts = 2.5
        else:
            tv_val = float(avg_tv)
            if tv_val >= 10.0:
                tv_pts = 5.0
            elif tv_val >= 1.0:
                tv_pts = 3.0
            else:
                tv_pts = 0.0

        frgn = val.get("외인순매수20일(억)")
        frgn_pts = 1.25 if (frgn is None or pd.isna(frgn)) else (2.5 if float(frgn) > 0 else 0.0)

        inst = val.get("기관순매수20일(억)")
        inst_pts = 1.25 if (inst is None or pd.isna(inst)) else (2.5 if float(inst) > 0 else 0.0)

        liquidity_score = tv_pts + frgn_pts + inst_pts
        total_score = round(
            max(0.0, min(100.0, quality_score + stability_score + valuation_score + liquidity_score)),
            1,
        )
    else:
        valuation_score = None
        liquidity_score = None
        # 비상장사는 시장·유동성 제외 후 65점 재무 영역을 100점 기준으로 비율 환산
        total_score = round(
            max(0.0, min(100.0, (quality_score + stability_score) / 65.0 * 100.0)),
            1,
        )

    # 등급 산출
    if total_score >= 85.0:
        grade = "S등급"
    elif total_score >= 70.0:
        grade = "A등급"
    elif total_score >= 55.0:
        grade = "B등급"
    else:
        grade = "C등급"

    # 판정 산출
    combined_flag_text = ", ".join(flags) if flags else "양호"
    has_high_risk = any(pat in combined_flag_text for pat in _HIGH_RISK_FLAG_PATTERNS)

    if total_score < 55.0 or has_high_risk:
        verdict = "❌ 탈락"
    elif combined_flag_text == "양호" and total_score >= 70.0:
        verdict = "✅ 통과"
    else:
        verdict = "⚠️ 주의"

    return {
        "종합점수": total_score,
        "등급": grade,
        "판정": verdict,
        "_score_breakdown": {
            "퀄리티·수익성": round(quality_score, 1),
            "재무안정성": round(stability_score, 1),
            "밸류에이션": round(valuation_score, 1) if valuation_score is not None else None,
            "유동성·수급": round(liquidity_score, 1) if liquidity_score is not None else None,
        },
    }
