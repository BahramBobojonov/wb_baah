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

date_from = '2024-11-20'
date_to = '2024-12-20'

#credentials_file = '/home/baakhofficial/wbauto/bahram/cred.json'
credentials_file = r"C:\Users\vivar\wb_baah\tasks\files_for_server\cred.json"
spreadsheet_key = "15thyGyoR3qUud50Z1L7nwaN6aNob6rqwF4qA4w1UfnQ"
sheet_name = "Инвесторы"  # Укажите имя листа


api_key = 'eyJhbGciOiJFUzI1NiIsImtpZCI6IjIwMjQxMTE4djEiLCJ0eXAiOiJKV1QifQ.eyJlbnQiOjEsImV4cCI6MTc0OTE1OTA0NiwiaWQiOiIwMTkzOTYyOC01NjgyLTczYzEtOGEzNC00OWVmNjNkYjIwYjEiLCJpaWQiOjI3Nzg3NDUxLCJvaWQiOjEyOTgwNiwicyI6NzkzNCwic2lkIjoiZmJkMjY3NjItNDE2NC00ZTUxLWJjODktZjIzZWY3MzhlOTBiIiwidCI6ZmFsc2UsInVpZCI6Mjc3ODc0NTF9.haxwKVnVJj7JarXas18uuk-q3kOlLWxQbX0ZffBfksNYUhvUtUQM90HbGxTwSfbvPC1v871Wl0zR-lLEElyy8w'

def get_wb_commission(api_key):
    headers = {"Authorization": api_key}
    url = 'https://common-api.wildberries.ru/api/v1/tariffs/commission'

    response = requests.get(url, headers=headers)
    response.raise_for_status()  # Проверяем, что запрос успешен
    data = response.json()

    # Добавляем поле actual_date для каждого элемента отчёта
    for item in data.get('report', []):
        item['actual_date'] = datetime.now()

    # Преобразуем список словарей в DataFrame
    df = pd.DataFrame(data.get('report', []))
    return df


# Затем можно получить итоговый DataFrame:
df_result = get_wb_commission(api_key)
df_result.columns = df_result.columns.str.lower()

df_result.to_sql('commission', engine, schema='products', if_exists='append', index=False)

def delete_old_paid_storage_records(engine):
    """
    Удаляет старые записи из таблицы reports.paid_storage, оставляя только последнюю запись для каждого поставщика и даты.

    :param engine: Экземпляр SQLAlchemy Engine для подключения к базе данных.
    """
    query = """
    DELETE FROM products.commission a
    USING (
        SELECT subjectid,actual_date::date,  MAX(actual_date) AS max_update_time
        FROM products.commission
        GROUP BY subjectid, actual_date::date
    ) AS latest
    WHERE a.subjectid = latest.subjectid
    and a.actual_date::date = latest.actual_date::date
      AND a.actual_date < latest.max_update_time;
    """
    with engine.begin() as connection:
        connection.execute(text(query))
    return print("Данные успешно обновлены")

delete_old_paid_storage_records(engine)


query = """
select * from   products.commission
where actual_date::date = (select max(actual_date::date) from products.commission)
"""
with engine.begin() as connection:
    result = connection.execute(text(query))
    df = pd.DataFrame(result.fetchall(), columns=result.keys())


df[df.select_dtypes(include=['number']).columns] = df.select_dtypes(include=['number']).fillna(0)

df.rename(columns = {'kgvpmarketplace':'Склад продавца — везу на склад WB',
                     'kgvpsupplier':'Склад продавца - везу самостоятельно до клиента/ Склад продавца - Курьером WB',
                     'kgvpsupplierexpress':'Склад продавца - везу самостоятельно до клиента экспресс',
                     'paidstoragekgvp':'Склад WB',
                     'parentname':'Категория',
                     'subjectname':'Предмет'}, inplace=True)

gc = gspread.service_account(filename='/home/baakhofficial/wbauto/bahram/cred.json')
#gc = gspread.service_account(filename=r"C:\Users\vivar\wb_baah\tasks\files_for_server\cred.json")

# Открываем Google Таблицу по ключу
spreadsheet = gc.open_by_key("1JeBCJUFMJ6FTWS1SrTDlhYoI9yspJkuF7VEUF1uRtoI")

# Открываем нужный лист
worksheet = spreadsheet.worksheet("Комиссия")

# Загружаем DataFrame в Google Таблицу
set_with_dataframe(worksheet, df)