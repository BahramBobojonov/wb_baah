#!/usr/bin/env python3

import requests
import pandas as pd
from sqlalchemy import text
from datetime import datetime, timedelta
from sqlalchemy import create_engine
import time
import gspread

engine = create_engine('postgresql://bahram:Dadajonim99@94.103.84.245:5432/wb_baah')

#credentials_file = '/home/baakhofficial/wbauto/bahram/cred.json'
#gc = gspread.service_account(filename='/home/baakhofficial/wbauto/bahram/cred.json')

gc = gspread.service_account(filename=r"C:\Users\vivar\wb_baah\tasks\files_for_server\cred.json")
worksheet = gc.open_by_key("15thyGyoR3qUud50Z1L7nwaN6aNob6rqwF4qA4w1UfnQ").sheet1
# Перенесем в Пандас поскольку так тупо проще работать
df_investors = pd.DataFrame(worksheet.get_all_records())
df_investors = df_investors[(df_investors['API ключ'] != '')&(df_investors['API ключ'] != None)]



#df_investors = df_investors.head(2)
#df_investors = df_investors[df_investors['Имя Юрлица']=='ИП Баах Р.Н.']
dict_api = dict(zip(df_investors['API ключ'], df_investors['Имя Юрлица']))
start_date = '2025-09-01'
end_date = datetime.today().strftime('%Y-%m-%d')
def get_detail_fin_report(api_key, start_date, end_date):
    url = "https://statistics-api.wildberries.ru/api/v5/supplier/reportDetailByPeriod"
    headers = {
        'Authorization': api_key,
        'Content-Type': 'application/json'
    }
    params = {
        'dateFrom': start_date,
        'dateTo': end_date
    }
    response = requests.get(url, headers=headers, params=params)
    #print(response.status_code)
    if response.status_code == 200:
        df = pd.DataFrame(response.json(), dtype=object)
        return df


api_key = list(dict_api.keys())[2]  
company_name = dict_api[api_key]
df = get_detail_fin_report(api_key, start_date, end_date)
df.to_csv('test.csv', index=False, sep =',')

from sqlalchemy import create_engine

# Подключение к локальной БД
engine_local = create_engine('postgresql://postgres:Dadajonim99@localhost:5432/postgres')

# Название таблицы, куда сохраняем
table_name = 'wb_fin_report'

# Сохраняем df в Postgres, если таблицы нет — создаст
df.to_sql(table_name, engine_local, if_exists='replace', index=False)

print(f"Данные сохранены в таблицу {table_name} на localhost:5432")



# def get_detail_fin_report_all_ip(dict_api, start_date, end_date):
#     for api_key, supplier in dict_api.items():
#         df = get_detail_fin_report(api_key=api_key, start_date=start_date, end_date=end_date)
#         print(supplier)
#         if df is not None and not df.empty:
#             df['supplier'] = supplier
#             df['update_time'] = datetime.now()
#             df.columns = df.columns.str.lower()
#             #df.to_sql(name='acceptance', con=engine, schema='reports', if_exists='append', index=False)
#             #delete_old_paid_storage_records(engine)
#     return df








# from datetime import datetime, timedelta
# from dateutil.relativedelta import relativedelta
# import pandas as pd

# def get_detail_fin_report_all_ip(dict_api, start_date, end_date):
#     start_date = datetime.strptime(start_date, "%Y-%m-%d")
#     end_date = datetime.strptime(end_date, "%Y-%m-%d")

#     for api_key, supplier in dict_api.items():
#         current_start_date = start_date
#         combined_df = pd.DataFrame()  # Для объединения результатов для текущего API

#         while current_start_date < end_date:
#             # Определяем конец текущего периода
#             current_end_date = (current_start_date + relativedelta(months=6)) - timedelta(days=1)

#             # Убеждаемся, что не выходим за пределы конечной даты
#             if current_end_date > end_date:
#                 current_end_date = end_date

#             # Получение данных за текущий период
#             df = get_detail_fin_report(api_key=api_key,
#                                        start_date=current_start_date.strftime("%Y-%m-%d"),
#                                        end_date=current_end_date.strftime("%Y-%m-%d"))
#             print(supplier, current_start_date.strftime("%Y-%m-%d"), current_end_date.strftime("%Y-%m-%d"))

#             if df is not None and not df.empty:
#                 df['supplier'] = supplier
#                 df.columns = df.columns.str.lower()

#                 # Добавляем данные в общий DataFrame для текущего API
#                 combined_df = pd.concat([combined_df, df], ignore_index=True)
#             time.sleep(60)
#             # Переход к следующему периоду
#             current_start_date += relativedelta(months=6)

#         # Сохранение объединённого DataFrame для текущего API в базу данных
#         if not combined_df.empty:
#             combined_df['update_time'] = datetime.now()
#             save_data(combined_df)
#             delete_old_paid_storage_records(engine)
#           # Пауза между запросами для API

#     return True


# def delete_old_paid_storage_records(engine):
#     """
#     Удаляет старые записи из таблицы reports.paid_storage, оставляя только последнюю запись для каждого поставщика и даты.

#     :param engine: Экземпляр SQLAlchemy Engine для подключения к базе данных.
#     """
#     query = """
#     DELETE FROM reports.detail_finance_reports a
#     USING (
#         SELECT supplier, realizationreport_id, MAX(update_time) AS max_update_time
#         FROM reports.detail_finance_reports
#         GROUP BY supplier, realizationreport_id
#     ) AS latest
#     WHERE a.supplier = latest.supplier
#       AND a.realizationreport_id = latest.realizationreport_id
#       AND a.update_time < latest.max_update_time;
#     """
#     with engine.begin() as connection:
#         connection.execute(text(query))
#     return print("Данные успешно обновлены")

# from sqlalchemy.orm import sessionmaker
# import sqlalchemy

# Session = sessionmaker(bind=engine)
# session = Session()

# def save_data(combined_df):
#     try:
#         combined_df.to_sql(
#             name='detail_finance_reports',
#             con=engine,
#             schema='reports',
#             if_exists='append',
#             index=False
#         )
#     except sqlalchemy.exc.SQLAlchemyError as e:
#         print(f"Ошибка при записи в базу данных: {e}")
#         engine.rollback()  # Убедитесь, что транзакция откатывается

# print((datetime.now()))
# df = get_detail_fin_report_all_ip(dict_api, start_date, end_date)
