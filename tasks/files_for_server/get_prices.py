#!/usr/bin/env python3

import requests
import pandas as pd
from sqlalchemy import create_engine, MetaData
from sqlalchemy import create_engine, text
import time
import datetime
import gspread
from gspread_dataframe import set_with_dataframe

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


def get_prices(api_key, company_name, limit=1000):
    URL = "https://discounts-prices-api.wildberries.ru/api/v2/list/goods/filter"
    HEADERS = {
        "Authorization": api_key,
        "Content-Type": "application/json"
    }

    offset = 0
    all_prices = []

    while True:
        params = {
            "limit": limit,
            "offset": offset
        }

        response = requests.get(URL, headers=HEADERS, params=params)
        if response.status_code != 200:
            print(f"Ошибка запроса цен для {company_name}:", response.text)
            break

        data = response.json()
        #print(data)
        prices = data.get("data", {}).get("listGoods", [])

        for price in prices:
            for size in price.get("sizes", []):
                all_prices.append({
                    "company": company_name,
                    "nmID": price["nmID"],
                    "vendorCode": price["vendorCode"],
                    "sizeID": size["sizeID"],
                    "techSizeName": size["techSizeName"],
                    "price": size["price"],
                    "discountedPrice": size["discountedPrice"],
                    "clubDiscountedPrice": size["clubDiscountedPrice"],
                    "currency": price["currencyIsoCode4217"],
                    "discount": price["discount"],
                    "clubDiscount": price["clubDiscount"]
                })

        if len(prices) < limit:
            break  # Все цены получены

        offset += limit
        time.sleep(1)  # Соблюдаем ограничение по запросам

    return all_prices


def fetch_all_prices(dict_api):
    all_data = []

    for api_key, company_name in dict_api.items():
        prices = get_prices(api_key, company_name)
        all_data.extend(prices)

    return pd.DataFrame(all_data)


result_df = fetch_all_prices(dict_api)

result_df.columns = result_df.columns.str.lower()
result_df = result_df.astype(str)
result_df['actual_date'] = datetime.date.today()
result_df.to_sql('prices', engine, schema='products', if_exists='append', index=False)


query = """
 select * from products.prices frv 
"""
with engine.begin() as connection:
    result = connection.execute(text(query))
    all_cards = pd.DataFrame(result.fetchall(), columns=result.keys())

result_df = pd.concat([result_df, all_cards], ignore_index=True)

result_df.sort_values(by =['nmid','sizeid', 'actual_date'], ascending=[True, True, False], inplace = True)

result_df.drop_duplicates(subset=['sizeid','actual_date'], keep='first',  inplace = True)
result_df.to_sql('prices', engine, schema='products', if_exists='replace', index=False)

