#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import sys
import time
import base64
import json
import logging
import argparse
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple

import requests
import gspread
from google.oauth2.service_account import Credentials
from openpyxl import Workbook
from openpyxl.utils import get_column_letter

# Optional: psycopg2 for Postgres write
try:
    import psycopg2
    from psycopg2.extras import execute_values
    PSYCOPG2_AVAILABLE = True
except Exception:
    PSYCOPG2_AVAILABLE = False

# --------- Configuration (edit if needed) ----------
SPREADSHEET_ID = '15thyGyoR3qUud50Z1L7nwaN6aNob6rqwF4qA4w1UfnQ'
SHEET_NAME = 'Инвесторы'
CRED_FILE = 'cred.json'

# Postgres defaults (change if нужно)
PG_HOST = os.getenv('PG_HOST', 'localhost')
PG_PORT = int(os.getenv('PG_PORT', '5432'))
PG_USER = os.getenv('PG_USER', 'postgres')
PG_PASS = os.getenv('PG_PASS', '')
PG_DB = os.getenv('PG_DB', 'postgres')
PG_SCHEMA = os.getenv('PG_SCHEMA', 'public')
PG_TABLE = os.getenv('PG_TABLE', 'report_detail_by_period')

# WB API endpoints
WB_STATS_URL = 'https://statistics-api.wildberries.ru/api/v5/supplier/reportDetailByPeriod'
WB_ADV_UPD_URL = 'https://advert-api.wildberries.ru/adv/v1/upd'
DOCS_LIST_URL = 'https://documents-api.wildberries.ru/api/v1/documents/list'
DOCS_DOWNLOAD_ONE = 'https://documents-api.wildberries.ru/api/v1/documents/download'

# Logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# For burst throttling of single-download endpoint
_recent_downloads: List[float] = []

# --------- Helpers ----------
def _sanitize_filename(name: str) -> str:
    safe_chars = []
    for c in (name or ""):
        if c.isalnum() or c in ("-", "_", ".", " "):
            safe_chars.append(c)
        else:
            safe_chars.append("_")
    return ("".join(safe_chars)).strip().replace(" ", "_")

def _wb_headers_bearer(api_key: str) -> Dict[str, str]:
    return {'Authorization': f'Bearer {api_key}', 'Accept': 'application/json', 'Content-Type': 'application/json'}

def _wb_headers_auth(api_key: str) -> Dict[str, str]:
    # for statistics/adv which sometimes expect plain token in Authorization
    return {'Authorization': api_key, 'Accept': 'application/json'}

def authenticate_google_sheets(creds_file: str = CRED_FILE):
    scope = ['https://www.googleapis.com/auth/spreadsheets']
    creds = Credentials.from_service_account_file(creds_file, scopes=scope)
    client = gspread.authorize(creds)
    logger.info("Google Sheets auth OK")
    return client

def read_investors_data(client) -> List[Dict[str, str]]:
    sheet = client.open_by_key(SPREADSHEET_ID).worksheet(SHEET_NAME)
    rows = sheet.get_all_values()
    if not rows or len(rows) < 2:
        return []
    investors = []
    for row in rows[1:]:
        # ожидаем: Column C (index 2) = legal_name, Column E (index 4) = api_key
        legal_name = str(row[2]).strip() if len(row) > 2 else ''
        api_key = str(row[4]).strip() if len(row) > 4 else ''
        if legal_name and api_key:
            investors.append({'legal_name': legal_name, 'api_key': api_key})
    logger.info("Read %d investors from sheet", len(investors))
    return investors

def get_september_period() -> Tuple[str, str]:
    return '2025-09-01', '2025-09-30'

# --------- Save helpers ----------
def save_to_excel(records: List[Dict[str, Any]], output_path: Path, sheet_name: str = 'Sheet1'):
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name
    if not records:
        ws.append(["no_data"])
        wb.save(output_path)
        return
    # collect headers
    headers = []
    seen = set()
    for r in records:
        for k in r.keys():
            if k not in seen:
                seen.add(k)
                headers.append(k)
    ws.append(headers)
    for r in records:
        ws.append([r.get(h) for h in headers])
    for idx, _ in enumerate(headers, start=1):
        max_len = max([len(str(ws.cell(row=r, column=idx).value)) if ws.cell(row=r, column=idx).value is not None else 0 for r in range(1, ws.max_row+1)])
        ws.column_dimensions[get_column_letter(idx)].width = min(max_len + 2, 60)
    wb.save(output_path)

# --------- Statistics (reportDetailByPeriod) ----------
def fetch_report_detail_by_period(
    api_key: str,
    date_from: str,
    date_to: str,
    respect_rate_limit: bool = True,
    max_retries: int = 5,
) -> List[Dict[str, Any]]:
    """Paginate by rrdid. Observe rate limit: default respected (1 req/min)."""
    http = requests.Session()
    headers = _wb_headers_auth(api_key)
    results: List[Dict[str, Any]] = []
    rrdid = 0
    limit = 100000  # server side param; keep large but server will chunk
    while True:
        params = {'dateFrom': date_from, 'dateTo': date_to, 'limit': limit, 'rrdid': rrdid}
        attempt = 0
        backoff = 2
        while True:
            attempt += 1
            try:
                resp = http.get(WB_STATS_URL, headers=headers, params=params, timeout=60)
            except requests.RequestException as exc:
                if attempt <= max_retries:
                    logger.warning("Network error on stats request, retry %d/%d: %s", attempt, max_retries, exc)
                    time.sleep(backoff)
                    backoff = min(backoff * 2, 60)
                    continue
                raise
            if resp.status_code == 200:
                # API returns list or 'null'
                text = resp.text.strip() if resp.text else ""
                if text.lower() == 'null' or text == '':
                    return results
                try:
                    data = resp.json()
                except ValueError:
                    logger.error("Stats response is not JSON: %s", resp.text[:300])
                    raise
                if not isinstance(data, list):
                    logger.error("Expected list from stats API, got %s", type(data))
                    raise RuntimeError("Unexpected stats API response format")
                if not data:
                    return results
                results.extend(data)
                last = data[-1]
                last_rrd_id = last.get('rrd_id') or last.get('rrdId') or last.get('rrdid')
                if last_rrd_id is None:
                    logger.warning("No rrd_id in response last row -> stopping pagination")
                    return results
                rrdid = int(last_rrd_id)
                if respect_rate_limit:
                    logger.info("Respecting stats rate limit: sleeping 61s")
                    time.sleep(61)
                break
            if resp.status_code in (429, 500, 502, 503, 504):
                if attempt <= max_retries:
                    wait_sec = 65 if resp.status_code == 429 and respect_rate_limit else backoff
                    logger.warning("Stats HTTP %d, retry after %ds (attempt %d/%d)", resp.status_code, wait_sec, attempt, max_retries)
                    time.sleep(wait_sec)
                    backoff = min(backoff * 2, 120)
                    continue
            resp.raise_for_status()
    # unreachable

# --------- Advert UPD ----------
def fetch_adv_upd(api_key: str, date_from: str, date_to: str, respect_rate_limit: bool = True, max_retries: int = 5) -> List[Dict[str, Any]]:
    http = requests.Session()
    headers = _wb_headers_auth(api_key)
    params = {'from': date_from, 'to': date_to}
    attempt = 0
    backoff = 1
    while True:
        attempt += 1
        try:
            resp = http.get(WB_ADV_UPD_URL, headers=headers, params=params, timeout=60)
        except requests.RequestException as exc:
            if attempt <= max_retries:
                logger.warning("Adv network error, retry %d/%d", attempt, max_retries)
                time.sleep(backoff)
                backoff = min(backoff * 2, 30)
                continue
            raise
        if resp.status_code == 200:
            try:
                data = resp.json()
            except ValueError:
                raise RuntimeError("Adv response not JSON")
            if isinstance(data, list):
                if respect_rate_limit:
                    time.sleep(1)
                return data
            raise RuntimeError("Adv expected list")
        if resp.status_code in (429, 500, 502, 503, 504):
            if attempt <= max_retries:
                wait_sec = max(1, backoff)
                logger.warning("Adv HTTP %d, retry in %ds", resp.status_code, wait_sec)
                time.sleep(wait_sec)
                backoff = min(backoff * 2, 60)
                continue
        resp.raise_for_status()

# --------- Documents list & downloads ----------
def fetch_documents_list(
    api_key: str,
    begin_date: Optional[str] = None,
    end_date: Optional[str] = None,
    locale: str = 'ru',
    page_limit: int = 50,
    max_pages: int = 100,
) -> List[Dict[str, Any]]:
    url = DOCS_LIST_URL
    offset = 0
    documents: List[Dict[str, Any]] = []
    begin_norm = begin_date
    end_norm = end_date
    for _ in range(max_pages):
        params = {'locale': locale, 'limit': min(50, max(1, int(page_limit))), 'offset': offset}
        if begin_norm and end_norm:
            params['beginTime'] = begin_norm
            params['endTime'] = end_norm
        resp = requests.get(url, headers=_wb_headers_auth(api_key), params=params, timeout=60)
        if resp.status_code == 429:
            retry_after = resp.headers.get('Retry-After')
            sleep_s = int(retry_after) if retry_after and retry_after.isdigit() else 12
            logger.warning("Docs list rate limited, sleeping %ds", sleep_s)
            time.sleep(sleep_s)
            continue
        if not resp.ok:
            logger.error("Docs list error %s: %s", resp.status_code, resp.text)
            break
        data = resp.json() or {}
        docs = (data.get('data') or {}).get('documents') or []
        if not isinstance(docs, list):
            logger.warning("Docs list unexpected format")
            break
        documents.extend(docs)
        logger.info("Fetched %d docs (offset=%d)", len(docs), offset)
        if len(docs) < params['limit']:
            break
        offset += params['limit']
        time.sleep(1.2)
    return documents

def download_document_single(api_key: str, service_name: str, extension: str, save_dir: str, investor_name: str, max_retries: int = 3) -> Optional[str]:
    """
    Download one document via GET /documents/download.
    Observe limit: 1 request / 10 sec, burst 5. If 429 -> wait and retry.
    """
    global _recent_downloads
    # burst control
    while len(_recent_downloads) == 5:
        elapsed = time.time() - _recent_downloads[0]
        if elapsed >= 10:
            _recent_downloads.pop(0)
            break
        sleep_time = 10 - elapsed + 0.05
        logger.info("Burst limit reached, sleeping %.1fs", sleep_time)
        time.sleep(sleep_time)

    url = DOCS_DOWNLOAD_ONE
    params = {'serviceName': service_name, 'extension': extension}
    attempt = 0
    while attempt < max_retries:
        attempt += 1
        try:
            resp = requests.get(url, headers=_wb_headers_auth(api_key), params=params, timeout=180)
        except requests.RequestException as exc:
            logger.warning("Network error downloading %s (attempt %d): %s", service_name, attempt, exc)
            time.sleep(2 ** attempt)
            continue
        if resp.status_code == 429:
            wait = 10
            retry_after = resp.headers.get('Retry-After')
            if retry_after and retry_after.isdigit():
                wait = int(retry_after)
            logger.warning("429 for %s, waiting %ds (attempt %d/%d)", service_name, wait, attempt, max_retries)
            time.sleep(wait)
            continue
        if not resp.ok:
            logger.error("Download one error %d: %s", resp.status_code, resp.text[:300])
            return None
        data = resp.json().get('data') or {}
        file_name = data.get('fileName') or service_name
        ext = data.get('extension') or extension
        content_b64 = data.get('document')
        if not content_b64:
            logger.warning("Empty document for %s.%s", service_name, extension)
            return None
        inv_dir = Path(save_dir) / _sanitize_filename(investor_name)
        inv_dir.mkdir(parents=True, exist_ok=True)
        out_path = inv_dir / f"{_sanitize_filename(file_name)}.{_sanitize_filename(ext)}"
        try:
            with open(out_path, 'wb') as f:
                f.write(base64.b64decode(content_b64))
            logger.info("Saved %s", out_path)
            _recent_downloads.append(time.time())
            # keep only last 5 timestamps
            if len(_recent_downloads) > 5:
                _recent_downloads = _recent_downloads[-5:]
            return str(out_path)
        except Exception as exc:
            logger.error("Failed to write file %s: %s", out_path, exc)
            return None
    logger.error("Failed to download %s after %d attempts", service_name, max_retries)
    return None


# --------- Postgres write (optional) ----------
def write_sales_to_postgres(records: List[Dict[str, Any]]):
    if not PSYCOPG2_AVAILABLE:
        logger.warning("psycopg2 not available, skipping Postgres write")
        return
    if not records:
        logger.info("No sales records to write to Postgres")
        return
    conn = None
    try:
        conn = psycopg2.connect(host=PG_HOST, port=PG_PORT, user=PG_USER, password=PG_PASS, dbname=PG_DB)
        cur = conn.cursor()
        # Example: create table if not exists simple JSONB storage — adjust schema as needed
        cur.execute(f"""
            CREATE SCHEMA IF NOT EXISTS {PG_SCHEMA};
            CREATE TABLE IF NOT EXISTS {PG_SCHEMA}.{PG_TABLE} (
                id SERIAL PRIMARY KEY,
                rrd_id BIGINT,
                payload JSONB,
                created_at TIMESTAMP DEFAULT now()
            );
        """)
        # Prepare rows: store rrd_id (if exists) and payload
        rows = []
        for r in records:
            rrd_id = r.get('rrd_id') or r.get('rrdId') or r.get('rrdid')
            rows.append((rrd_id, json.dumps(r)))
        execute_values(cur,
                       f"INSERT INTO {PG_SCHEMA}.{PG_TABLE} (rrd_id, payload) VALUES %s",
                       rows, template=None)
        conn.commit()
        cur.close()
        logger.info("Wrote %d records to Postgres %s.%s", len(rows), PG_SCHEMA, PG_TABLE)
    except Exception as exc:
        logger.error("Postgres write failed: %s", exc)
    finally:
        if conn:
            conn.close()

# --------- Main script ----------
def main():
    parser = argparse.ArgumentParser(description="WB unified extractor: stats, adv, documents")
    parser.add_argument('--legal-name', default=None, help='Exact legal name to process (from Google Sheet). If omitted, process all.')
    parser.add_argument('--date-from', default=None, help='YYYY-MM-DD')
    parser.add_argument('--date-to', default=None, help='YYYY-MM-DD')
    parser.add_argument('--docs-save-dir', default='wb_documents', help='Directory for documents')
    parser.add_argument('--out-excel', default='wb_reports.xlsx', help='Excel output for adv/stats when using single investor')
    parser.add_argument('--write-pg', action='store_true', help='Write stats to Postgres')
    parser.add_argument('--no-rate-limit', action='store_true', help='Disable long sleeps for stats (for testing only)')
    args = parser.parse_args()

    # period
    if args.date_from and args.date_to:
        date_from = args.date_from
        date_to = args.date_to
    else:
        date_from, date_to = get_september_period()
        logger.info("Default period (September 2024): %s .. %s", date_from, date_to)

    client = authenticate_google_sheets()
    investors = read_investors_data(client)
    if not investors:
        logger.error("No investors found in sheet")
        sys.exit(2)

    targets = investors
    if args.legal_name:
        targets = [inv for inv in investors if inv.get('legal_name') == args.legal_name]
        if not targets:
            logger.error("Investor %s not found in sheet", args.legal_name)
            sys.exit(3)

    for inv in targets:
        legal = inv['legal_name']
        api_key = inv['api_key']
        logger.info("Processing %s", legal)

        # 1) stats
        try:
            stats = fetch_report_detail_by_period(api_key=api_key, date_from=date_from, date_to=date_to, respect_rate_limit=not args.no_rate_limit)
            logger.info("Fetched %d sales records for %s", len(stats), legal)
            if args.write_pg:
                write_sales_to_postgres(stats)
        except Exception as exc:
            logger.error("Failed to fetch stats for %s: %s", legal, exc)
            stats = []

        # 2) adv
        try:
            adv = fetch_adv_upd(api_key=api_key, date_from=date_from, date_to=date_to, respect_rate_limit=not args.no_rate_limit)
            logger.info("Fetched %d adv records for %s", len(adv), legal)
        except Exception as exc:
            logger.error("Failed to fetch adv for %s: %s", legal, exc)
            adv = []

        # Save stats+adv to Excel (two sheets) for this investor
        out_path = Path(f"{_sanitize_filename(legal)}_{args.out_excel}")
        try:
            save_multiple = {'продажи': stats, 'реклама': adv}
            # reuse save_to_excel for single sheet; create multi-sheet manually:
            wb = Workbook()
            first = True
            for sheet_name, records in save_multiple.items():
                if first:
                    ws = wb.active
                    ws.title = sheet_name
                    first = False
                else:
                    ws = wb.create_sheet(title=sheet_name)
                if not records:
                    ws.append(["no_data"])
                    continue
                # headers
                headers = []
                seen = set()
                for r in records:
                    for k in r.keys():
                        if k not in seen:
                            seen.add(k)
                            headers.append(k)
                ws.append(headers)
                for r in records:
                    ws.append([r.get(h) for h in headers])
                for idx, _ in enumerate(headers, start=1):
                    max_len = max([len(str(ws.cell(row=r, column=idx).value)) if ws.cell(row=r, column=idx).value is not None else 0 for r in range(1, ws.max_row+1)])
                    ws.column_dimensions[get_column_letter(idx)].width = min(max_len + 2, 60)
            wb.save(out_path)
            logger.info("Saved Excel %s", out_path)
        except Exception as exc:
            logger.error("Failed to save Excel for %s: %s", legal, exc)

        # 3) documents
        docs = fetch_documents_list(api_key=api_key, begin_date=date_from, end_date=date_to)
        logger.info("Found %d documents for %s", len(docs), legal)
        if not docs:
            continue
    
        saved_names = set()
    
        # Single-download all documents
        for d in docs:
            svc = d.get('serviceName')
            exts = d.get('extensions') or []
            if not svc or not exts:
                continue
            for ext in exts:
                # skip if already exists
                candidate_name = f"{_sanitize_filename(d.get('name') or svc)}.{_sanitize_filename(ext)}"
                inv_dir = Path(args.docs_save_dir) / _sanitize_filename(legal)
                inv_dir.mkdir(parents=True, exist_ok=True)
                candidate_path = inv_dir / candidate_name
                if candidate_path.exists():
                    continue
                download_document_single(api_key=api_key, service_name=svc, extension=ext, save_dir=args.docs_save_dir, investor_name=legal)

    logger.info("All done.")

if __name__ == '__main__':
    main()
