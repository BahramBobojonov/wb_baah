#!/usr/bin/env python3

import requests
import pandas as pd
from sqlalchemy import create_engine, text
from datetime import datetime, timedelta
import gspread
from gspread_dataframe import set_with_dataframe
import time

engine = create_engine('postgresql://bahram:Dadajonim99@94.103.84.245:5432/wb_baah')
#gc = gspread.service_account(filename=r"C:\Users\vivar\wb_baah\tasks\files_for_server\cred.json")

query = """
 select * from products.card_list frv 
"""
with engine.begin() as connection:
    result = connection.execute(text(query))
    all_cards = pd.DataFrame(result.fetchall(), columns=result.keys())


gc = gspread.service_account(filename='/home/baakhofficial/wbauto/bahram/cred.json')

spreadsheet = gc.open_by_key("17UqP_lUa7hDncBLuKSBuaxrkNRtCxBo0A0lFnUkMIGY")

# Открываем нужный лист
worksheet = spreadsheet.worksheet("Лист1")

print(datetime.now())

print('Начинаю выгрузку данных по Front ценам')
url = "https://card.wb.ru/cards/v2/detail"
params = {
    "appType": 0,
    "curr": "rub",
    "dest": -446085,
    "regions": "80,83,38,4,64,33,68,70,30,40,86,75,69,1,66,110,22,48,31,71,112,114",
    "spp": 99,
    "nm": "141081086"  # Здесь нужно указать артикул товара
}
#nm_list = (i for i in range(23862858, 350935731))

nm_list = list(all_cards['nmid'].unique())   
index = 0  # Начальный индекс

# Вместо генератора используем переменную-счётчик, чтобы удобно обновлять nm_value в случае ошибки
while index < len(nm_list):
    nm_value = nm_list[index]  # Берем текущее значение из списка
    try:
        params["nm"] = nm_value
        response = requests.get(url, params=params)
        data = response.json()  # Получаем JSON

        normalized_data = []  # Список для накопления данных по данному nm_value

        for card in data['data']['products']:  # Перебираем товары
            for size in card['sizes']:  # Перебираем размеры
                for stock in size['stocks']:  # Перебираем склады
                    normalized_data.append({
                        "nm_id": card['id'],
                        "sizeid": size['optionId'],
                        "subjectid": card['subjectId'],
                        "name": card['name'],
                        "rating": card['rating'],
                        "feedbacks": card['feedbacks'],
                        "pics": card['pics'],
                        "basic": size['price']['basic'] / 100,
                        "product": size['price']['product'] / 100,
                        "total": size['price']['total'] / 100,
                        "logistics": size['price']['logistics'] / 100,
                        "return": size['price']['return'] / 100,
                        "subjectParentId": card['subjectParentId'],
                        "supplier": card['supplier'],
                        "supplierId": card['supplierId'],
                        "nmFeedbacks": card['nmFeedbacks'],
                        # Новые поля из блока размера:

                        "size_name": size["name"],
                        "origName": size["origName"],
                        "rank": size["rank"],
                        "optionId": size["optionId"],

                        # Данные по складу:
                        "wh": stock['wh'],
                        "dtype": stock['dtype'],
                        "dist": stock['dist'],
                        "qty": stock['qty'],
                        "priority": stock['priority'],
                        "time1": stock['time1'],
                        "time2": stock['time2'],
                    })

        if normalized_data:  # Если данные получены, добавляем их в DataFrame и обновляем лист
            df = pd.DataFrame(normalized_data)
            df['actual_date'] = datetime.now()
            df.columns = df.columns.str.lower()
            #print(df.columns)
            df.to_sql('prices_from_front', engine, schema='products', if_exists='append', index=False)
            #current_row = len(worksheet.get_all_values()) + 1 
            #set_with_dataframe(worksheet, df, row=current_row, include_index=False, include_column_header=False)
            #set_with_dataframe(worksheet, df)

        index += 1  # Переходим к следующему nm_value
        time.sleep(1)  # Задержка между запросами

    except Exception as error:
        print(f"Ошибка при обработке nm_value = {nm_value}: {error}. Повтор через 60 секунд...")
        time.sleep(60)
        # В nm_value уже стоит значение, на котором произошла ошибка, поэтому цикл повторит попытку с ним

# def delete_old_paid_storage_records(engine):
#     """
#     Удаляет старые записи из таблицы reports.paid_storage, оставляя только последнюю запись для каждого поставщика и даты.

#     :param engine: Экземпляр SQLAlchemy Engine для подключения к базе данных.
#     """
#     query = """
#     DELETE FROM products.prices_from_front a
#     USING (
#         SELECT sizeid,actual_date::date,  MAX(actual_date) AS max_update_time
#         FROM products.prices_from_front
#         GROUP BY sizeid, actual_date::date
#     ) AS latest
#     WHERE a.sizeid = latest.sizeid
#     and a.actual_date::date = latest.actual_date::date
#       AND a.actual_date < latest.max_update_time;
#     """
#     with engine.begin() as connection:
#         connection.execute(text(query))
#     return print("Данные успешно обновлены")

# delete_old_paid_storage_records(engine)
print(datetime.now())