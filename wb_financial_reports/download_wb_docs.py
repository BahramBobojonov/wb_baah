import os
import base64
import requests
from pathlib import Path
import gspread
from google.oauth2.service_account import Credentials
import logging
import time

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Google Sheets
SPREADSHEET_ID = '15thyGyoR3qUud50Z1L7nwaN6aNob6rqwF4qA4w1UfnQ'
SHEET_NAME = 'Инвесторы'
CRED_FILE = 'cred.json'

# хранилище последних 5 скачиваний для burst-троттлинга
recent_downloads = []

def authenticate_google_sheets():
    scope = ['https://www.googleapis.com/auth/spreadsheets']
    creds = Credentials.from_service_account_file(CRED_FILE, scopes=scope)
    client = gspread.authorize(creds)
    return client

def read_investor(client, name):
    """Получить API ключ по имени инвестора."""
    sheet = client.open_by_key(SPREADSHEET_ID).worksheet(SHEET_NAME)
    all_values = sheet.get_all_values()[1:]  # пропускаем заголовок
    for row in all_values:
        legal_name = str(row[2]).strip()  # столбец C
        api_key = str(row[4]).strip()     # столбец E
        if legal_name == name:
            return api_key
    return None

def _wb_headers(api_key):
    return {'Authorization': f'Bearer {api_key}', 'Accept': 'application/json'}

def fetch_documents_list(api_key, begin=None, end=None):
    """Получаем список документов для инвестора."""
    url = 'https://documents-api.wildberries.ru/api/v1/documents/list'
    params = {'locale': 'ru', 'limit': 50, 'offset': 0}
    if begin and end:
        params['beginTime'] = begin
        params['endTime'] = end

    documents = []
    offset = 0
    while True:
        params['offset'] = offset
        resp = requests.get(url, headers=_wb_headers(api_key), params=params, timeout=60)
        if not resp.ok:
            logger.error(f"Failed to fetch documents list: {resp.status_code} {resp.text}")
            break
        data = resp.json().get('data') or {}
        docs = data.get('documents') or []
        if not docs:
            break
        documents.extend(docs)
        if len(docs) < params['limit']:
            break
        offset += len(docs)
    logger.info(f"Fetched {len(documents)} documents for investor")
    return documents

def download_document(api_key, service_name, extension, save_dir='wb_documents', investor_name='investor'):
    """Скачиваем один документ с учётом лимитов 1/10сек, burst 5."""
    global recent_downloads

    # Burst-троттлинг
    while len(recent_downloads) == 5:
        elapsed = time.time() - recent_downloads[0]
        if elapsed >= 10:
            recent_downloads.pop(0)
            break
        sleep_time = 10 - elapsed + 0.1
        logger.info(f"Rate limiting: sleeping {sleep_time:.1f}s before next download")
        time.sleep(sleep_time)

    url = 'https://documents-api.wildberries.ru/api/v1/documents/download'
    params = {'serviceName': service_name, 'extension': extension}

    try:
        resp = requests.get(url, headers=_wb_headers(api_key), params=params, timeout=180)
        if resp.status_code == 429:
            logger.warning(f"429 Too Many Requests for {service_name}, retrying after 10s...")
            time.sleep(10)
            resp = requests.get(url, headers=_wb_headers(api_key), params=params, timeout=180)
        resp.raise_for_status()
    except Exception as e:
        logger.error(f"Failed to download {service_name}.{extension}: {e}")
        return

    data = resp.json().get('data') or {}
    file_name = data.get('fileName') or service_name
    ext = data.get('extension') or extension
    content_b64 = data.get('document')
    if not content_b64:
        logger.warning(f"Empty document for {file_name}")
        return

    investor_dir = Path(save_dir) / investor_name
    investor_dir.mkdir(parents=True, exist_ok=True)
    out_path = investor_dir / f"{file_name}.{ext}"
    with open(out_path, 'wb') as f:
        f.write(base64.b64decode(content_b64))
    logger.info(f"Saved {out_path}")

    recent_downloads.append(time.time())

if __name__ == '__main__':
    client = authenticate_google_sheets()
    investor_name = "ИП Баах Р.Н."
    api_key = read_investor(client, investor_name)
    if not api_key:
        logger.error(f"Investor {investor_name} not found in Google Sheets")
        exit(1)

    documents = fetch_documents_list(api_key)

    for doc in documents:
        service_name = doc.get('serviceName')
        exts = doc.get('extensions') or []
        if not service_name or not exts:
            continue
        for ext in exts:
            download_document(api_key, service_name, ext, investor_name=investor_name)
