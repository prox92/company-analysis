import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator

DATA_DIR = "data"
DB_PATH = os.path.join(DATA_DIR, "financials.db")


@contextmanager
def _get_connection(db_path: str = DB_PATH) -> Iterator[sqlite3.Connection]:
    parent = os.path.dirname(db_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=10)
    try:
        yield conn
    finally:
        conn.close()


def init_db(db_path: str = DB_PATH) -> None:
    """재무제표 및 기업개황(KSIC) 캐시용 SQLite 테이블을 초기화한다."""
    with _get_connection(db_path) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS financials_cache (
                corp_code TEXT NOT NULL,
                bsns_year TEXT NOT NULL,
                reprt_code TEXT NOT NULL,
                fs_div TEXT NOT NULL,
                status TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (corp_code, bsns_year, reprt_code, fs_div)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS company_info_cache (
                corp_code TEXT PRIMARY KEY,
                corp_name TEXT NOT NULL,
                induty_code TEXT NOT NULL,
                ksic_major TEXT NOT NULL,
                status TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                detail_json TEXT NOT NULL DEFAULT '{}'
            )
            """
        )
        # 기존 DB에 detail_json 컬럼이 없으면 안전하게 마이그레이션
        cols = [r[1] for r in conn.execute("PRAGMA table_info(company_info_cache)").fetchall()]
        if "detail_json" not in cols:
            conn.execute(
                "ALTER TABLE company_info_cache ADD COLUMN detail_json TEXT NOT NULL DEFAULT '{}'"
            )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ai_summaries (
                corp_code TEXT NOT NULL,
                bsns_year TEXT NOT NULL,
                corp_name TEXT NOT NULL,
                model_name TEXT NOT NULL,
                is_bio INTEGER NOT NULL,
                summary_md TEXT NOT NULL,
                disclosures_json TEXT NOT NULL,
                rcept_no TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (corp_code, bsns_year)
            )
            """
        )
        conn.commit()


def get_cached_financials(
    corp_code: str,
    bsns_year: str,
    reprt_code: str = "11011",
    fs_div: str = "CFS",
    db_path: str = DB_PATH,
) -> list[dict[str, Any]] | None:
    """
    캐시된 재무제표 레코드 리스트를 반환한다.
    - 캐시 적중(데이터 있음): list[dict]
    - 캐시 적중(DART 조회 결과 없음 '013'): []
    - 캐시 미스: None
    """
    init_db(db_path)
    with _get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT payload_json
            FROM financials_cache
            WHERE corp_code = ? AND bsns_year = ? AND reprt_code = ? AND fs_div = ?
            """,
            (str(corp_code), str(bsns_year), str(reprt_code), str(fs_div)),
        ).fetchone()

    if row is None:
        return None
    try:
        parsed = json.loads(row[0])
        return parsed if isinstance(parsed, list) else None
    except json.JSONDecodeError:
        return None


def save_financials_cache(
    corp_code: str,
    bsns_year: str,
    reprt_code: str,
    fs_div: str,
    records: list[dict[str, Any]],
    status: str = "000",
    db_path: str = DB_PATH,
) -> None:
    """Open DART 재무제표 조회 결과를 SQLite 캐시에 저장(UPSERT)한다."""
    init_db(db_path)
    now = datetime.now().isoformat(timespec="seconds")
    payload = json.dumps(records, ensure_ascii=False)
    with _get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO financials_cache
                (corp_code, bsns_year, reprt_code, fs_div, status, payload_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(corp_code),
                str(bsns_year),
                str(reprt_code),
                str(fs_div),
                str(status),
                payload,
                now,
            ),
        )
        conn.commit()


def get_cached_valid_financial_corp_codes(
    bsns_year: str | None = None,
    db_path: str = DB_PATH,
) -> set[str]:
    """SQLite financials_cache에 유효한 재무제표(status='000')가 저장된 기업 고유번호 집합을 반환한다."""
    init_db(db_path)
    with _get_connection(db_path) as conn:
        if bsns_year:
            rows = conn.execute(
                """
                SELECT DISTINCT corp_code
                FROM financials_cache
                WHERE status = '000' AND bsns_year = ?
                """,
                (str(bsns_year).strip(),),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT DISTINCT corp_code
                FROM financials_cache
                WHERE status = '000'
                """
            ).fetchall()
    return {str(r[0]).strip().zfill(8) for r in rows if r and r[0]}


def get_cached_company_info(
    corp_code: str,
    db_path: str = DB_PATH,
) -> dict[str, Any] | None:
    """SQLite 캐시에서 기업개황(induty_code, ksic_major, 상세 개황 detail)을 조회한다. 미스 시 None 반환."""
    init_db(db_path)
    norm_code = str(corp_code).strip().zfill(8)
    with _get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT corp_code, corp_name, induty_code, ksic_major, status, updated_at, detail_json
            FROM company_info_cache
            WHERE corp_code = ?
            """,
            (norm_code,),
        ).fetchone()

    if row is None:
        return None
    try:
        detail = json.loads(row[6]) if row[6] else {}
        if not isinstance(detail, dict):
            detail = {}
    except json.JSONDecodeError:
        detail = {}
    return {
        "corp_code": row[0],
        "corp_name": row[1],
        "induty_code": row[2],
        "ksic_major": row[3],
        "status": row[4],
        "updated_at": row[5],
        "detail": detail,
    }


def save_company_info_cache(
    corp_code: str,
    corp_name: str,
    induty_code: str,
    ksic_major: str,
    status: str = "000",
    detail: dict[str, Any] | None = None,
    db_path: str = DB_PATH,
) -> None:
    """Open DART 기업개황(company.json)의 induty_code, KSIC 대분류 및 기본 개황 정보를 SQLite에 저장한다."""
    init_db(db_path)
    norm_code = str(corp_code).strip().zfill(8)
    now = datetime.now().isoformat(timespec="seconds")
    detail_payload = json.dumps(detail or {}, ensure_ascii=False)
    with _get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO company_info_cache
                (corp_code, corp_name, induty_code, ksic_major, status, updated_at, detail_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                norm_code,
                str(corp_name or "").strip(),
                str(induty_code or "").strip(),
                str(ksic_major or "").strip(),
                str(status),
                now,
                detail_payload,
            ),
        )
        conn.commit()


def get_all_cached_company_ksic(db_path: str = DB_PATH) -> dict[str, dict[str, str]]:
    """캐시된 전체 기업의 induty_code·ksic_major 매핑 딕셔너리를 일괄 조회한다."""
    init_db(db_path)
    with _get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT corp_code, induty_code, ksic_major FROM company_info_cache"
        ).fetchall()

    return {
        row[0]: {"induty_code": row[1], "ksic_major": row[2]}
        for row in rows
    }


def get_company_cache_stats(db_path: str = DB_PATH) -> dict[str, int]:
    """기업개황(KSIC) SQLite 캐시 현황 요약을 반환한다."""
    init_db(db_path)
    with _get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_entries,
                SUM(CASE WHEN status = '000' AND induty_code != '' THEN 1 ELSE 0 END) AS classified_entries
            FROM company_info_cache
            """
        ).fetchone()

    return {
        "total_entries": int(row[0] or 0) if row else 0,
        "classified_entries": int(row[1] or 0) if row else 0,
    }


def get_cached_ai_summary(
    corp_code: str,
    bsns_year: str,
    db_path: str = DB_PATH,
) -> dict[str, Any] | None:
    """SQLite ai_summaries 테이블에서 (corp_code, bsns_year) 기준 캐시된 AI 공시 요약을 조회한다."""
    init_db(db_path)
    norm_code = str(corp_code).strip().zfill(8)
    norm_year = str(bsns_year).strip()
    with _get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT corp_code, bsns_year, corp_name, model_name, is_bio,
                   summary_md, disclosures_json, rcept_no, updated_at
            FROM ai_summaries
            WHERE corp_code = ? AND bsns_year = ?
            """,
            (norm_code, norm_year),
        ).fetchone()

    if row is None:
        return None
    try:
        disclosures = json.loads(row[6]) if row[6] else []
    except json.JSONDecodeError:
        disclosures = []
    return {
        "corp_code": row[0],
        "bsns_year": row[1],
        "corp_name": row[2],
        "model_name": row[3],
        "is_bio": bool(row[4]),
        "summary": row[5],
        "disclosures": disclosures,
        "rcept_no": row[7],
        "updated_at": row[8],
    }


def save_ai_summary(
    corp_code: str,
    bsns_year: str,
    corp_name: str,
    model_name: str,
    is_bio: bool,
    summary_md: str,
    disclosures: list[dict[str, Any]] | None = None,
    rcept_no: str = "",
    db_path: str = DB_PATH,
) -> None:
    """AI 공시·주석 요약 결과를 SQLite ai_summaries 테이블에 저장(UPSERT)한다."""
    init_db(db_path)
    norm_code = str(corp_code).strip().zfill(8)
    norm_year = str(bsns_year).strip()
    now = datetime.now().isoformat(timespec="seconds")
    disc_json = json.dumps(disclosures or [], ensure_ascii=False)
    with _get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO ai_summaries
                (corp_code, bsns_year, corp_name, model_name, is_bio,
                 summary_md, disclosures_json, rcept_no, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                norm_code,
                norm_year,
                str(corp_name or "").strip(),
                str(model_name or "").strip(),
                1 if is_bio else 0,
                str(summary_md or ""),
                disc_json,
                str(rcept_no or "").strip(),
                now,
            ),
        )
        conn.commit()


def get_ai_cache_stats(db_path: str = DB_PATH) -> dict[str, int]:
    """AI 요약 SQLite 캐시 저장 건수를 반환한다."""
    init_db(db_path)
    with _get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT COUNT(*), COUNT(DISTINCT corp_code) FROM ai_summaries"
        ).fetchone()
    return {
        "total_summaries": int(row[0] or 0) if row else 0,
        "unique_corps": int(row[1] or 0) if row else 0,
    }


def get_cache_stats(db_path: str = DB_PATH) -> dict[str, int]:
    """로컬 SQLite 캐시 현황 요약을 반환한다."""
    init_db(db_path)
    with _get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_entries,
                SUM(CASE WHEN status = '000' THEN 1 ELSE 0 END) AS valid_entries,
                COUNT(DISTINCT corp_code) AS unique_corps
            FROM financials_cache
            """
        ).fetchone()

    total_entries = int(row[0] or 0) if row else 0
    valid_entries = int(row[1] or 0) if row else 0
    unique_corps = int(row[2] or 0) if row else 0
    return {
        "total_entries": total_entries,
        "valid_entries": valid_entries,
        "unique_corps": unique_corps,
    }


def clear_cache(db_path: str = DB_PATH) -> int:
    """재무제표 캐시 테이블의 모든 데이터를 삭제하고 삭제 건수를 반환한다."""
    init_db(db_path)
    with _get_connection(db_path) as conn:
        cursor = conn.execute("DELETE FROM financials_cache")
        conn.commit()
        return cursor.rowcount
