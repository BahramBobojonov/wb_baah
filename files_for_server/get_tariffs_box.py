#!/usr/bin/env python3

import pandas as pd
import requests
import datetime
import gspread
from datetime import datetime
from sqlalchemy import create_engine, MetaData
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from gspread_dataframe import set_with_dataframe

engine = create_engine('postgresql://bahram:Dadajonim99@94.103.84.245:5432/wb_baah')
connect = engine.connect()
credentials_file = '/home/baakhofficial/wbauto/bahram/cred.json'
#credentials_file = r"C:\Users\vivar\wb_baah\tasks\files_for_server\cred.json"



api_key = 'eyJhbGciOiJFUzI1NiIsImtpZCI6IjIwMjQxMTE4djEiLCJ0eXAiOiJKV1QifQ.eyJlbnQiOjEsImV4cCI6MTc0OTE1OTA0NiwiaWQiOiIwMTkzOTYyOC01NjgyLTczYzEtOGEzNC00OWVmNjNkYjIwYjEiLCJpaWQiOjI3Nzg3NDUxLCJvaWQiOjEyOTgwNiwicyI6NzkzNCwic2lkIjoiZmJkMjY3NjItNDE2NC00ZTUxLWJjODktZjIzZWY3MzhlOTBiIiwidCI6ZmFsc2UsInVpZCI6Mjc3ODc0NTF9.haxwKVnVJj7JarXas18uuk-q3kOlLWxQbX0ZffBfksNYUhvUtUQM90HbGxTwSfbvPC1v871Wl0zR-lLEElyy8w'

def get_wb_commission(api_key):
    headers = {"Authorization": api_key}
    url = 'https://common-api.wildberries.ru/api/v1/tariffs/box'
    params = {
        "date": datetime.today().strftime(format="%Y-%m-%d")
    }

    response = requests.get(url, headers=headers, params=params)
    response.raise_for_status()  # Проверяем, что запрос успешен
    data = response.json()
    all_data = pd.DataFrame()
    for item in data['response']['data']['warehouseList']:
        item['dtNextBox'] = data['response']['data']['dtNextBox']
        item['dtTillMax'] = data['response']['data']['dtTillMax']
        item['actual_date'] = datetime.now()
        df = pd.DataFrame([item])
        all_data = pd.concat([all_data, df], ignore_index=True)
    
    return all_data


# Затем можно получить итоговый DataFrame:
df_result = get_wb_commission(api_key)
df_result.columns = df_result.columns.str.lower()
df_result['warehousename'].nunique()


df_result.to_sql('tariffs_box', engine, schema='products', if_exists='append', index=False)

def delete_old_paid_storage_records(engine):
    """
    Удаляет старые записи из таблицы reports.paid_storage, оставляя только последнюю запись для каждого поставщика и даты.

    :param engine: Экземпляр SQLAlchemy Engine для подключения к базе данных.
    """
    query = """
    DELETE FROM products.tariffs_box a
    USING (
        SELECT warehousename,actual_date::date,  MAX(actual_date) AS max_update_time
        FROM products.tariffs_box
        GROUP BY warehousename, actual_date::date
    ) AS latest
    WHERE a.warehousename = latest.warehousename
    and a.actual_date::date = latest.actual_date::date
      AND a.actual_date < latest.max_update_time;
    """
    with engine.begin() as connection:
        connection.execute(text(query))
    return print("Данные успешно обновлены")

delete_old_paid_storage_records(engine)


# query = """
# select * from   products.commission
# where actual_date::date = (select max(actual_date::date) from products.commission)
# """
# with engine.begin() as connection:
#     result = connection.execute(text(query))
#     df = pd.DataFrame(result.fetchall(), columns=result.keys())


# df[df.select_dtypes(include=['number']).columns] = df.select_dtypes(include=['number']).fillna(0)

# df.rename(columns = {'kgvpmarketplace':'Склад продавца — везу на склад WB',
#                      'kgvpsupplier':'Склад продавца - везу самостоятельно до клиента/ Склад продавца - Курьером WB',
#                      'kgvpsupplierexpress':'Склад продавца - везу самостоятельно до клиента экспресс',
#                      'paidstoragekgvp':'Склад WB',
#                      'parentname':'Категория',
#                      'subjectname':'Предмет'}, inplace=True)

# gc = gspread.service_account(filename='/home/baakhofficial/wbauto/bahram/cred.json')
# #gc = gspread.service_account(filename=r"C:\Users\vivar\wb_baah\tasks\files_for_server\cred.json")

# # Открываем Google Таблицу по ключу
# spreadsheet = gc.open_by_key("1JeBCJUFMJ6FTWS1SrTDlhYoI9yspJkuF7VEUF1uRtoI")

# # Открываем нужный лист
# worksheet = spreadsheet.worksheet("Комиссия")

# # Загружаем DataFrame в Google Таблицу
# set_with_dataframe(worksheet, df)