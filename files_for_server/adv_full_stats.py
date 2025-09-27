#!/usr/bin/env python3

import pandas as pd
import requests
from datetime import datetime, timedelta
import time
import gspread
from sqlalchemy import create_engine, MetaData
from sqlalchemy.dialects.postgresql import insert

# Подключение к базе данных
engine = create_engine('postgresql://bahram:Dadajonim99@94.103.84.245:5432/wb_baah')
connect = engine.connect()

date_from = (datetime.now() - timedelta( days=3)).strftime('%Y-%m-%d')
date_to = (datetime.now()).strftime('%Y-%m-%d')

credentials_file = '/home/baakhofficial/wbauto/bahram/cred.json'
#credentials_file = 'cred.json'
spreadsheet_key = "15thyGyoR3qUud50Z1L7nwaN6aNob6rqwF4qA4w1UfnQ"
sheet_name = "Инвесторы"  # Укажите имя листа
engine = create_engine('postgresql://bahram:Dadajonim99@94.103.84.245:5432/wb_baah')


def get_sheet_data_as_dataframe(credentials_file, spreadsheet_key, sheet_name):
    """
    Получает данные из указанного листа Google Sheets и возвращает их в формате DataFrame.
    :param credentials_file: Путь к файлу с учетными данными (JSON).
    :param spreadsheet_key: Ключ таблицы Google Sheets.
    :param sheet_name: Имя листа в таблице Google Sheets.
    :return: DataFrame с данными из листа Google Sheets.

    """
    # Авторизация через gspread
    gc = gspread.service_account(filename=credentials_file)

    # Открытие таблицы и листа
    worksheet = gc.open_by_key(spreadsheet_key).worksheet(sheet_name)

    # Загрузка данных в DataFrame
    data = worksheet.get_all_records(expected_headers=None)
    df = pd.DataFrame(data, dtype=object)
    return df


def get_campaign_adverts(api_key, status):
    """
    Получает статистику кампаний через API Wildberries.

    :param api_key: str, API-ключ для авторизации
    :param campaign_ids: list, список ID кампаний (максимум 100)
    :param dates: dict, диапазон дат {"from": "YYYY-MM-DD", "to": "YYYY-MM-DD"}
    :param interval: str, интервал (например, "last_7_days")
    :return: dict, статистика кампаний
    """

    url = "https://advert-api.wildberries.ru/adv/v1/promotion/adverts"

    headers = {
        "Authorization": api_key
    }

    params = {
        "status": status
    }

    response = requests.post(url, headers=headers, params=params)
    if response.status_code == 200:
        result = requests.post(url, headers=headers, params=params).json()
        return result
    else:
        return None




def fetch_adv_stats(api_key, adverts_result,  supplier_name):
    url ='https://advert-api.wildberries.ru/adv/v2/fullstats'
    headers = {
    "Authorization": api_key
    }

    params = [{"id": c['advertId'], "interval":{"begin":date_from, "end": date_to}} for c in adverts_result]
    response = requests.post(url, headers=headers,json=params)
    if response.status_code == 200:
        try:
            # Пытаемся преобразовать в JSON
            data = requests.post(url, headers=headers,json=params).json()
            if not data or not isinstance(data, list):
                print(f"Ошибка в данных API: {data}")
                return None
            all_camp_data = []
            for c in data:
                for d in c['days']:
                    for a in d['apps']:
                        for nm in a['nm']:
                            #Добавляем необходимые поля
                            nm['appType'] = a['appType']
                            nm['date'] = d['date']
                            nm['advertId'] = c['advertId']
                            nm['supplier'] = supplier_name  # Добавляем поле поставщика
                            all_camp_data.append(nm)
            return all_camp_data
        except ValueError:
            print("Ответ не является валидным JSON")
            print("Ответ:", response.text)
            return None
    else:
        print("Ошибка в запросе:", response.text)
        return None




df = get_sheet_data_as_dataframe(credentials_file, spreadsheet_key, sheet_name)
df = df[(df['API ключ'] != '')&(df['API ключ'] != None)&~((df['Имя Юрлица'] == 'TD') | (df['Имя Юрлица'] == 'ИП Крапивина С.А.'))]

#df = df[df['Имя Юрлица']=='ИП Баах И.Л.']
dict_api = dict(zip(df['API ключ'], df['Имя Юрлица']))


all_dataframes = pd.DataFrame()

statuses = [7, 9, 11]

for status in statuses:
    all_data = []

    for api_key, supplier_name in dict_api.items():
        # Получаем результат с рекламными кампаниями
        res = get_campaign_adverts(api_key=api_key, status=status)
        # print(res)
        # Если res равен None, пропускаем эту итерацию
        if res is None:
            print(f"Нет данных для {supplier_name} с API ключом {api_key}. Пропускаем...")
            continue
        time.sleep(60)
        # Получаем статистику для рекламы
        all_camp_data = fetch_adv_stats(api_key=api_key, adverts_result=res, supplier_name=supplier_name)

        # Если all_camp_data равен None, пропускаем эту итерацию
        if all_camp_data is None:
            print(f"Нет статистики для {supplier_name} с API ключом {api_key}. Пропускаем...")
            continue

        # Добавляем данные в общий список
        all_data.extend(all_camp_data)
        time.sleep(60)
    # Преобразуем все собранные данные в DataFrame
    df_all = pd.DataFrame(all_data)
    df_all['status_type'] = status
    all_dataframes = pd.concat([all_dataframes, df_all], ignore_index=True)

all_dataframes.rename(columns={'nmId': 'nm_id', "date": "adv_date"}, inplace=True)
all_dataframes.columns = all_dataframes.columns.str.lower()

all_dataframes = all_dataframes.astype({
        "views": "int32",
        "clicks": "int32",
        "ctr": "float32",
        "cpc": "float32",
        "sum": "float32",
        "atbs": "int32",
        "orders": "int32",
        "cr": "float32",
        "shks": "int32",
        "sum_price": "int32",
        "name": "string",
        "nm_id": "int32",
        "apptype": "int32",
        "advertid": "int32",
        "supplier": "string"
    })

    # Преобразование дат
all_dataframes["adv_date"] = pd.to_datetime(all_dataframes["adv_date"])

meta = MetaData(schema='analytics')
meta.reflect(bind=engine)
print(meta.tables.keys())

# Получение таблицы
table = meta.tables['analytics.adv_fullstats']

# Формирование списка данных для вставки
insrt_vals = all_dataframes.to_dict(orient='records')

# Размер чанка (например, 1000 строк)
chunk_size = 1000

# Подготовка INSERT-запроса
insrt_stmnt = insert(table)

# Добавление "ON CONFLICT DO UPDATE" для PostgreSQL
do_update_stmt = insrt_stmnt.on_conflict_do_update(
    index_elements=["supplier", "advertid", "adv_date", "nm_id", "apptype","name","status_type"],  # Уникальный индекс (конфликт по полям индекса)
    set_={  # Указываем, какие поля будут обновляться
        "views": insrt_stmnt.excluded.views,
        "clicks": insrt_stmnt.excluded.clicks,
        "ctr": insrt_stmnt.excluded.ctr,
        "cpc": insrt_stmnt.excluded.cpc,
        "sum": insrt_stmnt.excluded.sum,
        "atbs": insrt_stmnt.excluded.atbs,
        "orders": insrt_stmnt.excluded.orders,
        "cr": insrt_stmnt.excluded.cr,
        "shks": insrt_stmnt.excluded.shks,
        "sum_price": insrt_stmnt.excluded.sum_price
    }
)

# Вставка данных чанками
with engine.begin() as connection:
    for i in range(0, len(insrt_vals), chunk_size):
        chunk = insrt_vals[i:i + chunk_size]
        chunk_stmt = do_update_stmt.values(chunk)  # Вставляем текущий чанк
        connection.execute(chunk_stmt)  # Выполнение запроса