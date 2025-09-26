#!/usr/bin/env python3

import requests
import pandas as pd
from sqlalchemy import create_engine, MetaData
from sqlalchemy import create_engine, text
import time
import datetime
import gspread
from gspread_dataframe import set_with_dataframe
import ast

#credentials_file = r"C:\Users\vivar\wb_baah\tasks\files_for_server\cred.json"
credentials_file ='/home/baakhofficial/wbauto/bahram/cred.json'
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


df = get_sheet_data_as_dataframe(credentials_file, spreadsheet_key, sheet_name)
df = df[(df['API ключ'] != '')&(df['API ключ'] != None)&~((df['Имя Юрлица'] == 'TD') | (df['Имя Юрлица'] == 'ИП Крапивина С.А.'))]

dict_api = dict(zip(df['API ключ'], df['Имя Юрлица']))

import requests
import time
import pandas as pd


def get_cards(api_key, company_name):
    URL = "https://content-api.wildberries.ru/content/v2/get/cards/list"
    HEADERS = {
        "Authorization": api_key,
        "Content-Type": "application/json"
    }

    cursor = {"limit": 100}
    all_cards = []

    while True:
        payload = {
            "settings": {
                "cursor": cursor,
                "filter": {
                    "withPhoto": -1
                }
            }
        }

        response = requests.post(URL, headers=HEADERS, json=payload)
        if response.status_code != 200:
            print(f"Ошибка запроса для {company_name}:", response.text)
            break

        data = response.json()
        cards = data.get("cards", [])

        for card in cards:
            card["supplier"] = company_name  # Добавляем информацию о владельце API
            all_cards.append(card)

        if len(cards) < cursor["limit"]:
            break  # Все карточки получены

        last_card = cards[-1]
        cursor = {
            "limit": 100,
            "updatedAt": last_card["updatedAt"],
            "nmID": last_card["nmID"]
        }

        time.sleep(2)  # Задержка, чтобы не превысить лимит запросов

    return all_cards


def fetch_all_cards(dict_api):
    all_data = []

    for api_key, company_name in dict_api.items():
        cards = get_cards(api_key, company_name)
        all_data.extend(cards)

    return pd.DataFrame(all_data)


result_df = fetch_all_cards(dict_api)


result_df = result_df.astype(str)
result_df['dimensions'] = result_df['dimensions'].apply(ast.literal_eval)

# Разворачиваем словари в отдельные столбцы
dimensions_df = pd.json_normalize(result_df['dimensions'])

# Объединяем с основным DataFrame (удаляем оригинальный столбец dimensions)
result_df = result_df.drop(columns=['dimensions']).join(dimensions_df)
result_df.columns = result_df.columns.str.lower()
result_df= result_df.astype(str)
print(result_df.columns)
result_df.to_sql('card_list', engine, schema='products', if_exists='append', index=False)

query = """
 select * from products.card_list frv 
"""
with engine.begin() as connection:
    result = connection.execute(text(query))
    all_cards = pd.DataFrame(result.fetchall(), columns=result.keys())

result_df = pd.concat([result_df, all_cards], ignore_index=True)

result_df.drop_duplicates(subset='nmid', inplace = True)
result_df['update_date'] = datetime.date.today()
result_df.to_sql('card_list', engine, schema='products', if_exists='replace', index=False)

gc = gspread.service_account(filename='/home/baakhofficial/wbauto/bahram/cred.json')
#gc = gspread.service_account(filename=r"C:\Users\vivar\wb_baah\tasks\files_for_server\cred.json")

# Открываем Google Таблицу по ключу
spreadsheet = gc.open_by_key("1JeBCJUFMJ6FTWS1SrTDlhYoI9yspJkuF7VEUF1uRtoI")

# Открываем нужный лист
worksheet = spreadsheet.worksheet("Карточки товаров")

# Загружаем DataFrame в Google Таблицу
set_with_dataframe(worksheet, result_df)
