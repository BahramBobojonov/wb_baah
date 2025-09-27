#!/usr/bin/env python3

import requests
import pandas as pd
import gspread
from datetime import datetime, timedelta
from sqlalchemy import create_engine, text
import time
engine = create_engine('postgresql://bahram:Dadajonim99@94.103.84.245:5432/wb_baah')

#credentials_file = '/home/baakhofficial/wbauto/bahram/cred.json'
gc = gspread.service_account(filename='/home/baakhofficial/wbauto/bahram/cred.json')

#gc = gspread.service_account(filename='cred.json')
worksheet = gc.open_by_key("15thyGyoR3qUud50Z1L7nwaN6aNob6rqwF4qA4w1UfnQ").sheet1
# Перенесем в Пандас поскольку так тупо проще работать
df_investors = pd.DataFrame(worksheet.get_all_records())
df_investors = df_investors[(df_investors['API ключ'] != '')&(df_investors['API ключ'] != None)]


start_date = (datetime.today() - timedelta(days=8)).strftime('%Y-%m-%d')
end_date = datetime.today().strftime('%Y-%m-%d')



def get_paid_storage_data(start_date, end_date):
    taskId =''
    all_df = pd.DataFrame()
    for idx, row in df_investors.iterrows():
        ip = row['Имя Юрлица']
        api_key = row['API ключ']
        url = "https://seller-analytics-api.wildberries.ru/api/v1/paid_storage"
        headers = {
            'Authorization': api_key,
            'Content-Type': 'application/json'
        }
        # Параметры запроса
        params = {
            'dateFrom': start_date,
            'dateTo': end_date
        }

        response = requests.get(url, headers=headers, params=params)

        if response.status_code==200:
            taskId = response.json()['data']['taskId']
        else:
            print(f"Ошибка: {response.status_code} для ИП{ip}")
        time.sleep(60)

        url = f"https://seller-analytics-api.wildberries.ru/api/v1/paid_storage/tasks/{taskId}/download"

        # Ваш API-токен Wildberries (укажите ваш реальный токен)
        headers = {
            'Authorization': api_key,  # api_key нужно указать здесь
        }

        response_data = requests.get(url, headers=headers)

        if response_data.status_code == 200:
            df = pd.DataFrame(response_data.json())
            df['supplier'] = ip
            df.columns = df.columns.str.lower()
            df = df.replace('', None)
            df['update_time'] = datetime.now()
            df.to_sql(name='paid_storage', con=engine, schema='reports', if_exists='append', index=False)
            delete_old_paid_storage_records(engine)
        else:
            print(f"Ошибка: {response_data.status_code}")
    return "Данные успешно обновлены"


def delete_old_paid_storage_records(engine):
    """
    Удаляет старые записи из таблицы reports.paid_storage, оставляя только последнюю запись для каждого поставщика и даты.

    :param engine: Экземпляр SQLAlchemy Engine для подключения к базе данных.
    """
    query = """
    DELETE FROM reports.paid_storage ps1
    WHERE ps1.update_time < (
        SELECT MAX(ps2.update_time)
        FROM reports.paid_storage ps2
        WHERE ps1.supplier = ps2.supplier
        AND ps1.date = ps2.date
    );
    """

    with engine.begin() as connection:
        connection.execute(text(query))
    return print("Данные успешно обновлены")

print(datetime.now())
df = get_paid_storage_data(start_date, end_date)



