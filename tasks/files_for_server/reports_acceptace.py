#!/usr/bin/env python3

import requests
import pandas as pd
import gspread
from datetime import datetime, timedelta
from sqlalchemy import create_engine, text
import time
engine = create_engine('postgresql://bahram:Dadajonim99@94.103.84.245:5432/wb_baah')

credentials_file = '/home/baakhofficial/wbauto/bahram/cred.json'
gc = gspread.service_account(filename=credentials_file)

#gc = gspread.service_account(filename='cred.json')

worksheet = gc.open_by_key("15thyGyoR3qUud50Z1L7nwaN6aNob6rqwF4qA4w1UfnQ").sheet1
# Перенесем в Пандас поскольку так тупо проще работать
df_investors = pd.DataFrame(worksheet.get_all_records())
df_investors = df_investors[(df_investors['API ключ'] != '')&(df_investors['API ключ'] != None)]
dict_api = dict(zip(df_investors['API ключ'], df_investors['Имя Юрлица']))

start_date = (datetime.today() - timedelta(days=30))
end_date = datetime.today()

def get_acceptance_report(api_key, date_from, date_to):

    url = 'https://seller-analytics-api.wildberries.ru/api/v1/analytics/acceptance-report'

    headers = {
        "Authorization": api_key
    }

    params = {
        "dateFrom": date_from,
        "dateTo": date_to
    }
    response = requests.get(url=url, headers=headers, params=params)
    print(response.status_code)
    if response.status_code ==200:
        df = pd.DataFrame(response.json()['report'])
        return df


def get_acceptance_reports_by_all_ip(dict_api, start_date, end_date):
    for api, supplier in dict_api.items():
        df = get_acceptance_report(api_key=api, date_from=start_date, date_to=end_date)
        print(supplier)
        if df is not None and not df.empty:
            df['supplier'] = supplier
            df['update_time'] = datetime.now()
            df.columns = df.columns.str.lower()
            df.to_sql(name='acceptance', con=engine, schema='reports', if_exists='append', index=False)
            delete_old_paid_storage_records(engine)
    return df

def delete_old_paid_storage_records(engine):
    """
    Удаляет старые записи из таблицы reports.paid_storage, оставляя только последнюю запись для каждого поставщика и даты.

    :param engine: Экземпляр SQLAlchemy Engine для подключения к базе данных.
    """
    query = """
    DELETE FROM reports.acceptance a
    WHERE a.update_time < (
        SELECT MAX(a2.update_time)
        FROM reports.acceptance a2
        WHERE a.supplier = a2.supplier
        AND a.shkсreatedate = a2.shkсreatedate
    );
    """
    with engine.begin() as connection:
        connection.execute(text(query))
    return print("Данные успешно обновлены")


get_acceptance_reports_by_all_ip(dict_api, start_date, end_date)