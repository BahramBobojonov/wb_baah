#!/usr/bin/env python3


import gspread
import requests
import pandas as pd
from datetime import datetime, timedelta
import time
from sqlalchemy import create_engine, text

# Подключение к базе данных
engine = create_engine('postgresql://bahram:Dadajonim99@94.103.84.245:5432/wb_baah')
connect = engine.connect()

date_from = (datetime.now() - timedelta(days=31)).strftime('%Y-%m-%d')
date_to = (datetime.now()).strftime('%Y-%m-%d')

credentials_file = '/home/baakhofficial/wbauto/bahram/cred.json'
#credentials_file = r"C:\Users\vivar\wb_baah\tasks\files_for_server\cred.json"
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

#df = df[df['Имя Юрлица']=='ИП Баах И.Л.']
dict_api = dict(zip(df['API ключ'], df['Имя Юрлица']))


def fetch_data(api_key, start_date, end_date):
    url = "https://advert-api.wildberries.ru/adv/v1/upd"
    headers = {'Authorization': api_key}
    params = {'from': start_date, 'to': end_date}
    response = requests.get(url, headers=headers, params=params)

    if response.status_code == 200:
        return response.json()
    elif response.status_code == 401:
        print("Ошибка: неверный API-ключ или доступ запрещен.")
        return None  # Вместо continue
    else:
        print(f"Ошибка: {response.status_code} - {response.text}")
        return None


def generate_monthly_data(api_key, start_date, end_date):
    current_date = datetime.strptime(start_date, '%Y-%m-%d')
    end_date = datetime.strptime(end_date, '%Y-%m-%d')

    all_data = []

    while current_date <= end_date:
        month_start = current_date.strftime('%Y-%m-%d')
        next_month = current_date.replace(day=28) + timedelta(days=4)
        month_end = (next_month - timedelta(days=next_month.day)).strftime('%Y-%m-%d')

        print(f"Fetching data from {month_start} to {month_end} for API Key: {api_key}")
        data = fetch_data(api_key, month_start, month_end)

        if data:
            for item in data:
                # item['api_key'] = api_key  # Добавляем API ключ в данные
                all_data.append(item)

        current_date = next_month.replace(day=1)

        time.sleep(2)  # Добавляем задержку 20 секунд

    return all_data


# Начальная и конечная даты
start_date = "2025-01-01"

today = datetime.today()
next_month = today.replace(day=28) + timedelta(days=4)
end_date = (next_month - timedelta(days=next_month.day)).strftime('%Y-%m-%d')

final_data = []

# Цикл по всем API-ключам
for api_key, company_name in dict_api.items():
    print(f"Processing company: {company_name} (API Key: {api_key})")
    company_data = generate_monthly_data(api_key, start_date, end_date)

    if company_data:
        for item in company_data:
            item['supplier'] = company_name  # Добавляем имя юрлица в данные
        final_data.extend(company_data)
        print(datetime.now())

# Конвертируем в DataFrame
result_df = pd.DataFrame(final_data)
print(result_df.head())
print(datetime.now())


result_df['updTime'] = result_df['updTime'].str.slice(0, 19)
result_df['updTime'] = pd.to_datetime(result_df['updTime'])

result_df.columns = result_df.columns.str.lower()

query = """
delete from analytics.adv_upd 
where updtime>='2025-01-01'
"""

with engine.begin() as connection:
    connection.execute(text(query))


result_df.to_sql(name='adv_upd', con=engine, schema='analytics', if_exists='append', index=False)