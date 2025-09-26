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
from typing import List, Dict, Any, Optional, Tuple
from openpyxl import Workbook
from openpyxl.utils import get_column_letter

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
WB_ADV_UPD_URL = 'https://advert-api.wildberries.ru/adv/v1/upd'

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

def get_last_month_period() -> Tuple[str, str]:
    """Возвращает даты начала и конца прошлого календарного месяца в формате YYYY-MM-DD."""
    today = datetime.now()
    first_day_this_month = today.replace(day=1)
    last_day_prev_month = first_day_this_month - timedelta(days=1)
    first_day_prev_month = last_day_prev_month.replace(day=1)
    return first_day_prev_month.strftime('%Y-%m-%d'), last_day_prev_month.strftime('%Y-%m-%d')

def fetch_report_detail_by_period(
    api_key: str,
    date_from: str,
    date_to: str,
    limit: int = 100000,
    respect_rate_limit: bool = True,
    session: Optional[requests.Session] = None,
    max_retries: int = 5,
) -> List[Dict[str, Any]]:
    """Загружает отчёт детализации реализации с пагинацией по rrdid.

    - Стартуем с rrdid=0, далее используем rrd_id последней строки ответа.
    - Останавливаемся, когда API вернёт пустой список.
    - Соблюдаем лимит 1 запрос/мин на аккаунт при respect_rate_limit=True.
    """
    http = session or requests.Session()
    headers = {
        'Authorization': api_key,
        'Accept': 'application/json',
    }
    results: List[Dict[str, Any]] = []
    rrdid = 0

    while True:
        params = {
            'dateFrom': date_from,
            'dateTo': date_to,
            'limit': limit,
            'rrdid': rrdid,
        }

        attempt = 0
        backoff = 2
        while True:
            attempt += 1
            try:
                resp = http.get(WB_API_URL, headers=headers, params=params, timeout=60)
            except requests.RequestException as exc:
                if attempt <= max_retries:
                    logger.warning(f"Ошибка сети при запросе (попытка {attempt}/{max_retries}): {exc}")
                    time.sleep(backoff)
                    backoff = min(backoff * 2, 60)
                    continue
                logger.error(f"Не удалось выполнить запрос после {max_retries} попыток: {exc}")
                raise

            if resp.status_code == 200:
                # Некоторые окружения возвращают 'null' при отсутствии данных
                if resp.text and resp.text.strip().lower() == 'null':
                    logger.info("API вернул null, трактуем как пустой результат для текущей пагинации")
                    return results
                try:
                    data = resp.json()
                except ValueError:
                    logger.error("Ответ не является JSON")
                    raise
                if not isinstance(data, list):
                    logger.error(f"Ожидался список в ответе API. Код={resp.status_code} Фрагмент: {resp.text[:500]}")
                    raise RuntimeError("Unexpected response format")
                if not data:
                    # Конец пагинации
                    return results
                results.extend(data)
                last_rrd_id = data[-1].get('rrd_id') or data[-1].get('rrdId') or data[-1].get('rrdid')
                if last_rrd_id is None:
                    logger.warning("В ответе отсутствует rrd_id у последней строки, прекращаем пагинацию")
                    return results
                rrdid = int(last_rrd_id)
                # Соблюдаем лимит 1 запрос/минуту, если требуется
                if respect_rate_limit:
                    time.sleep(61)
                break

            if resp.status_code in (429, 500, 502, 503, 504):
                if resp.status_code == 429:
                    wait_sec = 65 if respect_rate_limit else backoff
                else:
                    wait_sec = backoff
                if attempt <= max_retries:
                    logger.warning(f"HTTP {resp.status_code}. Повтор через {wait_sec}с (попытка {attempt}/{max_retries})")
                    time.sleep(wait_sec)
                    backoff = min(backoff * 2, 120)
                    continue
            # Неуспешный статус вне ретраев
            logger.error(f"Ошибка API: {resp.status_code} - {resp.text[:500]}")
            resp.raise_for_status()

def find_investor_api_key(investors: List[Dict[str, str]], legal_name_filter: str) -> Optional[str]:
    """Возвращает API-ключ по точному совпадению названия юрлица."""
    for inv in investors:
        if inv.get('legal_name') == legal_name_filter:
            return inv.get('api_key')
    return None

def _sanitize_filename(name: str) -> str:
    """Безопасное имя файла из произвольной строки."""
    safe_chars = []
    for c in name:
        if c.isalnum() or c in ("-", "_", ".", " "):
            safe_chars.append(c)
        else:
            safe_chars.append("_")
    return ("".join(safe_chars)).strip().replace(" ", "_")

def _wb_headers_bearer(api_key: str) -> Dict[str, str]:
    # Для documents API требуется Bearer
    return {
        'Authorization': f'Bearer {api_key}',
        'Accept': 'application/json',
        'Content-Type': 'application/json',
    }

def save_to_excel(records: List[Dict[str, Any]], output_path: Path, sheet_name: str = 'Sheet1') -> None:
    """Сохраняет список словарей в Excel (.xlsx)."""
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name

    if not records:
        ws.append(["no_data"])
        wb.save(output_path)
        return

    # Собираем все ключи как заголовки (объединяем по всем записям)
    header_keys: List[str] = []
    seen: set = set()
    for rec in records:
        for key in rec.keys():
            if key not in seen:
                seen.add(key)
                header_keys.append(key)

    # Заголовок
    ws.append(header_keys)

    # Строки данных в порядке ключей заголовка
    for rec in records:
        row = [rec.get(k, None) for k in header_keys]
        ws.append(row)

    # Немного авто-ширины колонок
    for idx, key in enumerate(header_keys, start=1):
        max_len = max(
            [len(str(key))] + [len(str(ws.cell(row=r, column=idx).value)) if ws.cell(row=r, column=idx).value is not None else 0 for r in range(2, ws.max_row + 1)]
        )
        ws.column_dimensions[get_column_letter(idx)].width = min(max_len + 2, 60)

    wb.save(output_path)

def _write_sheet(ws, records: List[Dict[str, Any]]) -> None:
    if not records:
        ws.append(["no_data"])
        return
    header_keys: List[str] = []
    seen: set = set()
    for rec in records:
        for key in rec.keys():
            if key not in seen:
                seen.add(key)
                header_keys.append(key)
    ws.append(header_keys)
    for rec in records:
        row = [rec.get(k, None) for k in header_keys]
        ws.append(row)
    for idx, key in enumerate(header_keys, start=1):
        max_len = max(
            [len(str(key))] + [len(str(ws.cell(row=r, column=idx).value)) if ws.cell(row=r, column=idx).value is not None else 0 for r in range(2, ws.max_row + 1)]
        )
        ws.column_dimensions[get_column_letter(idx)].width = min(max_len + 2, 60)

def save_multiple_sheets(sheets: Dict[str, List[Dict[str, Any]]], output_path: Path) -> None:
    wb = Workbook()
    first = True
    for sheet_name, records in sheets.items():
        if first:
            ws = wb.active
            ws.title = sheet_name
            first = False
        else:
            ws = wb.create_sheet(title=sheet_name)
        _write_sheet(ws, records)
    wb.save(output_path)

def fetch_documents_list(
    api_key: str,
    begin_date: Optional[str] = None,
    end_date: Optional[str] = None,
    locale: str = 'ru',
    sort: Optional[str] = None,
    order: Optional[str] = None,
    category: Optional[str] = None,
    service_name: Optional[str] = None,
    page_limit: int = 50,
    max_pages: int = 100,
) -> List[Dict[str, Any]]:
    """Постранично получает список документов аккаунта."""
    url = 'https://documents-api.wildberries.ru/api/v1/documents/list'
    offset = 0
    documents: List[Dict[str, Any]] = []
    # Нормализуем даты до полного дня, если переданы в формате YYYY-MM-DD
    begin_norm = begin_date
    end_norm = end_date
    if begin_date and len(begin_date) == 10:
        begin_norm = begin_date + 'T00:00:00'
    if end_date and len(end_date) == 10:
        end_norm = end_date + 'T23:59:59'
    for _ in range(max_pages):
        params: Dict[str, Any] = {
            'locale': locale,
            'limit': min(50, max(1, int(page_limit))),
            'offset': offset,
        }
        if begin_norm and end_norm:
            params['beginTime'] = begin_norm
            params['endTime'] = end_norm
        if sort:
            params['sort'] = sort
        if order:
            params['order'] = order
        if category:
            params['category'] = category
        if service_name:
            params['serviceName'] = service_name
        try:
            resp = requests.get(url, headers=_wb_headers_bearer(api_key), params=params, timeout=60)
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
        time.sleep(1.2)
    return documents

def download_documents(api_key: str, params: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Скачивает несколько документов по [{extension, serviceName}, ...]."""
    if not params:
        return []
    url = 'https://documents-api.wildberries.ru/api/v1/documents/download/all'
    results: List[Dict[str, Any]] = []
    chunk_size = 50
    for i in range(0, len(params), chunk_size):
        chunk = params[i:i + chunk_size]
        body = {'params': chunk}
        try:
            resp = requests.post(url, headers=_wb_headers_bearer(api_key), json=body, timeout=180)
        except Exception as e:
            logger.error(f"Download request failed: {e}")
            continue
        if resp.status_code == 429:
            retry_after = resp.headers.get('Retry-After')
            sleep_s = int(retry_after) if retry_after and retry_after.isdigit() else 305
            logger.warning(f"Rate limited on download; sleeping {sleep_s}s...")
            time.sleep(sleep_s)
            try:
                resp = requests.post(url, headers=_wb_headers_bearer(api_key), json=body, timeout=180)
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
        time.sleep(1.0)
    return results

def save_documents_to_disk(legal_name: str, docs: List[Dict[str, Any]], base_dir: str = 'wb_documents') -> List[str]:
    """Сохраняет base64 документы на диск в папку инвестора."""
    saved_paths: List[str] = []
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

def choose_download_params_from_list(doc_list: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Строит параметры скачивания из списка документов."""
    params: List[Dict[str, Any]] = []
    for d in doc_list:
        service_name = d.get('serviceName')
        exts = d.get('extensions') or []
        extension = None
        if isinstance(exts, list) and exts:
            if 'pdf' in exts:
                extension = 'pdf'
            else:
                extension = exts[0]
        if service_name and extension:
            params.append({'serviceName': service_name, 'extension': extension})
    return params

def fetch_adv_upd(
    api_key: str,
    date_from: str,
    date_to: str,
    session: Optional[requests.Session] = None,
    max_retries: int = 5,
    respect_rate_limit: bool = True,
) -> List[Dict[str, Any]]:
    """Загружает историю затрат рекламы /adv/v1/upd за период [from..to]."""
    http = session or requests.Session()
    headers = {
        'Authorization': api_key,
        'Accept': 'application/json',
    }
    params = {
        'from': date_from,
        'to': date_to,
    }

    attempt = 0
    backoff = 1
    while True:
        attempt += 1
        try:
            resp = http.get(WB_ADV_UPD_URL, headers=headers, params=params, timeout=60)
        except requests.RequestException as exc:
            if attempt <= max_retries:
                time.sleep(backoff)
                backoff = min(backoff * 2, 30)
                continue
            raise

        if resp.status_code == 200:
            try:
                data = resp.json()
            except ValueError:
                raise RuntimeError('Ответ не является JSON')
            if isinstance(data, list):
                # Лимит 1 rps – на всякий случай
                if respect_rate_limit:
                    time.sleep(1)
                return data
            raise RuntimeError('Ожидался список в ответе API /adv/v1/upd')

        if resp.status_code in (429, 500, 502, 503, 504):
            if attempt <= max_retries:
                wait_sec = max(1, backoff)
                time.sleep(wait_sec)
                backoff = min(backoff * 2, 60)
                continue
        resp.raise_for_status()

def main():
    parser = argparse.ArgumentParser(description='WB: Отчёты Wildberries')
    parser.add_argument('--legal-name', default='ИП Баах Р.Н.', help='Фильтр юрлица из Google Sheets')
    parser.add_argument('--date-from', dest='date_from', default=None, help='Дата начала периода (YYYY-MM-DD или RFC3339)')
    parser.add_argument('--date-to', dest='date_to', default=None, help='Дата конца периода (YYYY-MM-DD)')
    parser.add_argument('--output', default='report.xlsx', help='Файл для сохранения Excel (.xlsx)')
    parser.add_argument('--no-rate-limit', action='store_true', help='Не ждать 1 минуту между запросами (для тестов)')
    parser.add_argument('--adv-upd', action='store_true', help='Выгрузить историю затрат рекламы /adv/v1/upd')
    parser.add_argument('--full-flow', action='store_true', help='Единый сценарий: продажи → реклама → документы')
    parser.add_argument('--docs-save-dir', dest='docs_save_dir', default='wb_documents', help='Каталог для сохранения документов')
    args = parser.parse_args()

    # Даты периода: по умолчанию прошлый месяц
    if args.date_from and args.date_to:
        date_from = args.date_from
        date_to = args.date_to
    else:
        date_from, date_to = get_last_month_period()
        logger.info(f"Период по умолчанию прошлый месяц: {date_from}..{date_to}")

    # Читаем инвесторов из Google Sheets
    client = authenticate_google_sheets()
    investors = read_investors_data(client)
    api_key = find_investor_api_key(investors, args.legal_name)
    if not api_key:
        logger.error(f"Не найден API-ключ для юрлица: {args.legal_name}")
        sys.exit(2)

    out_path = Path(args.output)
    if args.full_flow:
        logger.info(f"Полный сценарий для: {args.legal_name}")
        sale_data = fetch_report_detail_by_period(
            api_key=api_key,
            date_from=date_from,
            date_to=date_to,
            respect_rate_limit=not args.no_rate_limit,
        )
        adv_data = fetch_adv_upd(
            api_key=api_key,
            date_from=date_from,
            date_to=date_to,
            respect_rate_limit=not args.no_rate_limit,
        )
        save_multiple_sheets({'reportDetailByPeriod': sale_data, 'adv_upd': adv_data}, out_path)
        logger.info(f"Excel сохранён: {out_path}")
        docs_list = fetch_documents_list(api_key=api_key, begin_date=date_from, end_date=date_to)
        if docs_list:
            params = choose_download_params_from_list(docs_list)
            if params:
                downloaded = download_documents(api_key=api_key, params=params)
                if downloaded:
                    save_documents_to_disk(args.legal_name, downloaded, base_dir=args.docs_save_dir)
        logger.info("Полный сценарий завершён")
    elif args.adv_upd:
        logger.info(f"Загружаем историю затрат рекламы для: {args.legal_name}")
        adv_data = fetch_adv_upd(
            api_key=api_key,
            date_from=date_from,
            date_to=date_to,
            respect_rate_limit=not args.no_rate_limit,
        )
        save_to_excel(adv_data, out_path, sheet_name='adv_upd')
        logger.info(f"Сохранено записей: {len(adv_data)} в Excel файл: {out_path}")
    else:
        logger.info(f"Загружаем отчёт детализации реализации для: {args.legal_name}")
        sale_data = fetch_report_detail_by_period(
            api_key=api_key,
            date_from=date_from,
            date_to=date_to,
            respect_rate_limit=not args.no_rate_limit,
        )
        save_to_excel(sale_data, out_path, sheet_name='reportDetailByPeriod')
        logger.info(f"Сохранено записей: {len(sale_data)} в Excel файл: {out_path}")

if __name__ == '__main__':
    main()