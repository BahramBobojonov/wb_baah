import os
import sys
from datetime import datetime, timedelta
import gspread
from google.oauth2.service_account import Credentials
import requests
import psycopg2
from psycopg2 import sql
from psycopg2.extras import execute_values
from dateutil.relativedelta import relativedelta
import json
import logging
import time
import base64
from pathlib import Path
import argparse
import csv
from collections import deque
from typing import Tuple

# Set up logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Google Sheets configuration
SPREADSHEET_ID = '15thyGyoR3qUud50Z1L7nwaN6aNob6rqwF4qA4w1UfnQ'
SHEET_NAME = 'Инвесторы'
CRED_FILE = 'cred.json'

# Postgres configuration
PG_HOST = 'localhost'
PG_PORT = 5432
PG_USER = 'postgres'
PG_PASS = 'Dadajonim99'
PG_DB = 'postgres'  # Default DB, change if needed
SCHEMA_NAME = 'wb'
TABLE_NAME = 'report_detail_by_period'

# WB API base URL
WB_API_URL = 'https://statistics-api.wildberries.ru/api/v5/supplier/reportDetailByPeriod'

def authenticate_google_sheets():
    """Authenticate with Google Sheets using service account."""
    try:
        scope = ['https://www.googleapis.com/auth/spreadsheets']
        creds = Credentials.from_service_account_file(CRED_FILE, scopes=scope)
        client = gspread.authorize(creds)
        logger.info("Google Sheets authentication successful.")
        return client
    except Exception as e:
        logger.error(f"Google Sheets authentication failed: {e}")
        raise

def read_investors_data(client):
    """Read investors data from Google Sheets."""
    try:
        sheet = client.open_by_key(SPREADSHEET_ID).worksheet(SHEET_NAME)
        all_values = sheet.get_all_values()
        if not all_values:
            return []
        # Skip header row (index 0)
        investors = []
        for row in all_values[1:]:
            if len(row) < 5:
                continue
            legal_name = str(row[2]).strip() if row[2] else ''  # Column C (0-based index 2)
            api_key = str(row[4]).strip() if row[4] else ''     # Column E (0-based index 4)
            if api_key and legal_name:
                investors.append({'legal_name': legal_name, 'api_key': api_key})
        logger.info(f"Read {len(investors)} valid investors from sheet.")
        return investors
    except Exception as e:
        logger.error(f"Failed to read Google Sheets: {e}")
        raise


def _sanitize_filename(name: str) -> str:
    """Make a safe filename from arbitrary string."""
    safe = "".join(c if c.isalnum() or c in ("-", "_", ".", " ") else "_" for c in name)
    return safe.strip().replace(" ", "_")


def _wb_headers(api_key: str) -> dict:
    return {
        'Authorization': f'Bearer {api_key}',
        'Accept': 'application/json',
        'Content-Type': 'application/json',
    }


def fetch_documents_list(api_key: str,
                         begin_date: str | None = None,
                         end_date: str | None = None,
                         locale: str = 'ru',
                         sort: str | None = None,
                         order: str | None = None,
                         category: str | None = None,
                         service_name: str | None = None,
                         page_limit: int = 50,
                         max_pages: int = 100) -> list[dict]:
    """Fetch paginated list of documents for an account.

    Respects per-account rate-limit (1 request per 10 seconds, burst 5) with a conservative sleep on 429.
    """
    url = 'https://documents-api.wildberries.ru/api/v1/documents/list'
    offset = 0
    documents: list[dict] = []

    for _ in range(max_pages):
        params: dict[str, object] = {
            'locale': locale,
            'limit': min(50, max(1, int(page_limit))),
            'offset': offset,
        }
        if begin_date and end_date:
            params['beginTime'] = begin_date
            params['endTime'] = end_date
        if sort:
            params['sort'] = sort
        if order:
            params['order'] = order
        if category:
            params['category'] = category
        if service_name:
            params['serviceName'] = service_name

        try:
            resp = requests.get(url, headers=_wb_headers(api_key), params=params, timeout=60)
        except Exception as e:
            logger.error(f"Documents list request failed: {e}")
            break

        if resp.status_code == 429:
            retry_after = resp.headers.get('Retry-After')
            sleep_s = int(retry_after) if retry_after and retry_after.isdigit() else 12
            logger.warning(f"Rate limited on list; sleeping {sleep_s}s...")
            time.sleep(sleep_s)
            continue

        if not resp.ok:
            logger.error(f"Documents list error {resp.status_code}: {resp.text}")
            break

        data = resp.json() or {}
        docs = (data.get('data') or {}).get('documents') or []
        if not isinstance(docs, list):
            logger.warning("Unexpected list response format; stopping pagination")
            break

        documents.extend(docs)
        logger.info(f"Fetched {len(docs)} docs (offset={offset})")
        if len(docs) < params['limit']:
            break
        offset += params['limit']

        # Respect conservative pacing to avoid hitting per-account limits
        time.sleep(1.2)

    return documents


def download_documents(api_key: str, params: list[dict]) -> list[dict]:
    """Download multiple documents by [{extension, serviceName}, ...].

    Returns a list of dicts: {fileName, extension, document}.
    Handles both array and single-object 'data' responses.
    """
    if not params:
        return []

    url = 'https://documents-api.wildberries.ru/api/v1/documents/download/all'
    results: list[dict] = []

    # API allows up to 50 per request; chunk accordingly
    chunk_size = 50

    # Token-bucket pacing: 1 req / 5 minutes, burst 5
    # Keep timestamps of last successful requests and throttle before new request
    recent_requests: deque[float] = deque(maxlen=5)

    for i in range(0, len(params), chunk_size):
        chunk = params[i:i + chunk_size]
        body = {'params': chunk}

        # Throttle according to burst=5, refill=1 per 300s
        while len(recent_requests) == recent_requests.maxlen:
            oldest = recent_requests[0]
            now_ts = time.time()
            elapsed = now_ts - oldest
            if elapsed >= 300:
                break
            sleep_s = max(0.0, 300 - elapsed) + 0.5
            logger.info(f"Respecting download rate limit; sleeping {sleep_s:.1f}s before next request")
            time.sleep(sleep_s)

        try:
            resp = requests.post(url, headers=_wb_headers(api_key), json=body, timeout=180)
        except Exception as e:
            logger.error(f"Download request failed: {e}")
            continue

        if resp.status_code == 429:
            retry_after = resp.headers.get('Retry-After')
            sleep_s = int(retry_after) if retry_after and retry_after.isdigit() else 305
            logger.warning(f"Rate limited on download; sleeping {sleep_s}s...")
            time.sleep(sleep_s)
            # retry once after sleep
            try:
                resp = requests.post(url, headers=_wb_headers(api_key), json=body, timeout=180)
            except Exception as e:
                logger.error(f"Download retry failed: {e}")
                continue

        if not resp.ok:
            logger.error(f"Download error {resp.status_code}: {resp.text}")
            continue

        data = resp.json() or {}
        payload = data.get('data')
        if isinstance(payload, list):
            results.extend(payload)
        elif isinstance(payload, dict):
            results.append(payload)
        else:
            logger.warning("Unexpected download response format; skipping chunk")

        # Mark successful request time for pacing
        recent_requests.append(time.time())

        # Small spacing to avoid hammering even within burst
        time.sleep(0.5)

    return results


def save_documents_to_disk(legal_name: str, docs: list[dict], base_dir: str = 'wb_documents') -> list[str]:
    """Save base64 documents to disk under per-investor directory. Returns list of file paths."""
    saved_paths: list[str] = []
    investor_dir = Path(base_dir) / _sanitize_filename(legal_name)
    investor_dir.mkdir(parents=True, exist_ok=True)

    for item in docs:
        file_name = item.get('fileName') or item.get('serviceName') or f"document_{int(time.time()*1000)}"
        ext = item.get('extension') or 'bin'
        content_b64 = item.get('document')
        if not content_b64:
            logger.warning(f"No content for {file_name}, skipping")
            continue
        try:
            content = base64.b64decode(content_b64)
        except Exception as e:
            logger.error(f"Failed to decode base64 for {file_name}: {e}")
            continue
        out_path = investor_dir / f"{_sanitize_filename(file_name)}.{_sanitize_filename(ext)}"
        try:
            with open(out_path, 'wb') as f:
                f.write(content)
            saved_paths.append(str(out_path))
        except Exception as e:
            logger.error(f"Failed to save {out_path}: {e}")

    logger.info(f"Saved {len(saved_paths)} files to {investor_dir}")
    return saved_paths


def choose_download_params_from_list(doc_list: list[dict]) -> list[dict]:
    """Build download params from list API results: pick a reasonable extension per document."""
    params: list[dict] = []
    for d in doc_list:
        service_name = d.get('serviceName')
        exts = d.get('extensions') or []
        extension = None
        # Prefer pdf if available, otherwise first available
        if isinstance(exts, list) and exts:
            if 'pdf' in exts:
                extension = 'pdf'
            else:
                extension = exts[0]
        if service_name and extension:
            params.append({'serviceName': service_name, 'extension': extension})
    return params


def write_documents_list_files(legal_name: str, doc_list: list[dict], base_dir: str = 'wb_documents') -> Tuple[str, str | None]:
    """Save documents list into CSV and, if possible, XLSX. Returns (csv_path, xlsx_path_or_None)."""
    investor_dir = Path(base_dir) / _sanitize_filename(legal_name)
    investor_dir.mkdir(parents=True, exist_ok=True)
    csv_path = investor_dir / 'documents_list.csv'
    xlsx_path = investor_dir / 'documents_list.xlsx'

    fields = ['serviceName', 'name', 'category', 'extensions', 'creationTime', 'viewed']
    try:
        with open(csv_path, 'w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            for d in doc_list:
                row = {
                    'serviceName': d.get('serviceName'),
                    'name': d.get('name'),
                    'category': d.get('category'),
                    'extensions': ','.join(d.get('extensions') or []),
                    'creationTime': d.get('creationTime'),
                    'viewed': d.get('viewed'),
                }
                writer.writerow(row)
        logger.info(f"Saved documents list CSV: {csv_path}")
    except Exception as e:
        logger.error(f"Failed to write CSV {csv_path}: {e}")

    # Try to also write XLSX if openpyxl is available
    xlsx_written: str | None = None
    try:
        try:
            from openpyxl import Workbook  # type: ignore
        except Exception:  # pragma: no cover
            Workbook = None  # type: ignore
        if Workbook is not None:
            wb = Workbook()
            ws = wb.active
            ws.title = 'documents'
            ws.append(fields)
            for d in doc_list:
                ws.append([
                    d.get('serviceName'),
                    d.get('name'),
                    d.get('category'),
                    ','.join(d.get('extensions') or []),
                    d.get('creationTime'),
                    d.get('viewed'),
                ])
            wb.save(xlsx_path)
            xlsx_written = str(xlsx_path)
            logger.info(f"Saved documents list XLSX: {xlsx_path}")
    except Exception as e:
        logger.warning(f"XLSX write skipped: {e}")

    return (str(csv_path), xlsx_written)


def process_all_investors(begin_date: str | None = None,
                          end_date: str | None = None,
                          save_dir: str = 'wb_documents',
                          locale: str = 'ru',
                          sort: str | None = None,
                          order: str | None = None,
                          category: str | None = None,
                          service_name: str | None = None,
                          page_limit: int = 50,
                          max_pages: int = 100) -> None:
    """Main flow: read investors, list documents, download and save."""
    client = authenticate_google_sheets()
    investors = read_investors_data(client)
    if not investors:
        logger.warning("No investors found in Google Sheets.")
        return

    logger.info(f"Processing {len(investors)} investors...")
    for inv in investors:
        legal_name = inv['legal_name']
        api_key = inv['api_key']
        logger.info(f"Investor: {legal_name} — fetching documents list")

        docs_list = fetch_documents_list(api_key=api_key,
                                         begin_date=begin_date,
                                         end_date=end_date,
                                         locale=locale,
                                         sort=sort,
                                         order=order,
                                         category=category,
                                         service_name=service_name,
                                         page_limit=page_limit,
                                         max_pages=max_pages)
        if not docs_list:
            logger.info(f"No documents found for {legal_name}")
            continue

        # Save documents list for diagnostics
        write_documents_list_files(legal_name, docs_list, base_dir=save_dir)

        params = choose_download_params_from_list(docs_list)
        if not params:
            logger.info(f"No downloadable documents for {legal_name}")
            continue

        logger.info(f"Downloading {len(params)} documents for {legal_name}")
        downloaded = download_documents(api_key=api_key, params=params)
        if not downloaded:
            logger.info(f"No documents downloaded for {legal_name}")
            continue

        save_paths = save_documents_to_disk(legal_name, downloaded, base_dir=save_dir)

        # Diagnostics: compare requested vs downloaded counts
        if len(downloaded) != len(params):
            logger.warning(
                f"Downloaded mismatch for {legal_name}: requested={len(params)} got={len(downloaded)}"
            )


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='WB Documents downloader for investors from Google Sheets')
    parser.add_argument('--begin', dest='begin', type=str, default=os.getenv('WB_DOCS_BEGIN'), help='Начало периода (YYYY-MM-DD)')
    parser.add_argument('--end', dest='end', type=str, default=os.getenv('WB_DOCS_END'), help='Конец периода (YYYY-MM-DD)')
    parser.add_argument('--locale', dest='locale', type=str, default=os.getenv('WB_DOCS_LOCALE', 'ru'), choices=['ru','en','zh'], help='Язык полей category')
    parser.add_argument('--sort', dest='sort', type=str, choices=['date','category'], help='Сортировка списка документов')
    parser.add_argument('--order', dest='order', type=str, choices=['asc','desc'], help='Порядок данных (только с --sort)')
    parser.add_argument('--category', dest='category', type=str, help='ID категории документов (из поля name)')
    parser.add_argument('--service-name', dest='service_name', type=str, help='Уникальный ID документа для фильтрации')
    parser.add_argument('--save-dir', dest='save_dir', type=str, default=os.getenv('WB_DOCS_SAVE_DIR', 'wb_documents'), help='Каталог для сохранения файлов')
    parser.add_argument('--page-limit', dest='page_limit', type=int, default=int(os.getenv('WB_DOCS_PAGE_LIMIT', '50')), help='Лимит на страницу (<=50)')
    parser.add_argument('--max-pages', dest='max_pages', type=int, default=int(os.getenv('WB_DOCS_MAX_PAGES', '100')), help='Максимум страниц пагинации')

    args = parser.parse_args()

    process_all_investors(begin_date=args.begin,
                          end_date=args.end,
                          save_dir=args.save_dir,
                          locale=args.locale,
                          sort=args.sort,
                          order=args.order,
                          category=args.category,
                          service_name=args.service_name,
                          page_limit=args.page_limit,
                          max_pages=args.max_pages)