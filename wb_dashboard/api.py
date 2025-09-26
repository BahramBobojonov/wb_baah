import requests
import time
from datetime import datetime
from config import WB_HEADERS, AVAILABLE_METHODS, logger
from db import upsert_raw_data, aggregate_to_analytics

def call_wb_api(method: str, date_from: str, date_to: str, params: dict = None):
    """
    Универсальная функция для вызова API Wildberries.
    Поддерживает GET/POST, пагинацию для reportDetailByPeriod.
    Авто-запись в raw таблицу и агрегация.
    """
    if method not in AVAILABLE_METHODS:
        raise ValueError(f"Unsupported method: {method}. Available: {list(AVAILABLE_METHODS.keys())}")

    method_conf = AVAILABLE_METHODS[method]

    # Преобразуем даты в RFC3339
    try:
        date_from_rfc = datetime.fromisoformat(date_from).strftime("%Y-%m-%dT%H:%M:%SZ")
        date_to_rfc = datetime.fromisoformat(date_to).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception as e:
        logger.error(f"Invalid date format: {e}")
        raise

    # Определяем базовый URL
    base_url = "https://statistics-api.wildberries.ru" if method_conf["base"] == "statistics" else "https://suppliers-api.wildberries.ru"
    url = f"{base_url}{method_conf.get('path', method)}"

    all_data = []

    if method_conf["type"] == "POST":
        body = {"dateFrom": date_from_rfc, "dateTo": date_to_rfc}
        if params:
            body.update(params)
        try:
            response = requests.post(url, headers=WB_HEADERS, json=body)
            response.raise_for_status()
            data = response.json()
            if isinstance(data, list):
                all_data.extend(data)
            elif data:
                all_data.append(data)
            logger.info(f"POST API call successful for {method}: {len(all_data)} records")
        except requests.exceptions.RequestException as e:
            logger.error(f"POST API call failed for {method}: {e}")
            raise

    else:  # GET with pagination
        rrdid = 0
        limit = 100000
        while True:
            query_params = {"dateFrom": date_from_rfc, "dateTo": date_to_rfc, "limit": limit, "rrdid": rrdid}
            if params:
                query_params.update(params)
            try:
                response = requests.get(url, headers=WB_HEADERS, params=query_params)
                response.raise_for_status()
                data = response.json()
                if not isinstance(data, list) or not data:
                    break
                all_data.extend(data)
                rrdid = data[-1].get("rrd_id", 0)
                logger.info(f"Paginated GET API call for {method}: rrdid {rrdid}, {len(data)} records")
                # Защита от ограничения по запросам
                time.sleep(65)
            except requests.exceptions.RequestException as e:
                logger.error(f"GET API call failed for {method}: {e}")
                raise

    # Upsert в raw таблицу и агрегация
    if all_data:
        upsert_raw_data(method, all_data, date_from, date_to)
        table_name = f"wb_raw_{method.replace('/', '_').replace('-', '_')}"
        aggregate_to_analytics(table_name, date_from, date_to)
    else:
        logger.warning(f"No data returned for {method}")

    return all_data

# Пример AVAILABLE_METHODS для вставки в config.py
AVAILABLE_METHODS = {
    "reportDetailByPeriod": {"type": "GET", "base": "statistics", "path": "/api/v5/supplier/reportDetailByPeriod"},
    # Добавляйте новые методы здесь
}
