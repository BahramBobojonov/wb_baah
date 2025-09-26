#!/usr/bin/env python3

import requests
import pandas as pd
from sqlalchemy import create_engine, text
from datetime import datetime, timedelta
import gspread
from gspread_dataframe import set_with_dataframe
import time

engine = create_engine('postgresql://bahram:Dadajonim99@94.103.84.245:5432/wb_baah')
gc = gspread.service_account(filename=r"C:\Users\vivar\wb_baah\tasks\files_for_server\cred.json")

#gc = gspread.service_account(filename='/home/baakhofficial/wbauto/bahram/cred.json')

print(datetime.now())

query = """
 select * from products.card_list frv 
"""
with engine.begin() as connection:
    result = connection.execute(text(query))
    all_cards = pd.DataFrame(result.fetchall(), columns=result.keys())


#all_cards = all_cards[all_cards['nmid'].isin(['338612488','342476316'])]


nm_list = list(all_cards['nmid'].unique())
print(nm_list)
print('Начинаю выгрузку данных по WB кошельку')
all_data = pd.DataFrame()

for nm_id in nm_list:
    try:
        url = "https://static-basket-01.wbbasket.ru/vol1/global-payment/default-payment.json"

        headers = {
            "sec-ch-ua-platform": "\"Windows\"",
            "Referer": f"https://www.wildberries.ru/catalog/{nm_id}/detail.aspx?targetUrl=GP",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
            "sec-ch-ua-mobile": "?0"
        }

        response = requests.get(url, headers=headers)

        if response.status_code == 200:
            data = response.json().get('data')  # Используем .get() для предотвращения KeyError
            if data:  # Проверяем, что data не пустое
                df = pd.DataFrame(data)
                df['nm_id'] = nm_id
                all_data = pd.concat([df, all_data], ignore_index=True)
            else:
                print(f"Ошибка: 'data' отсутствует в JSON для nm_id={nm_id}")
        else:
            print(f"Ошибка запроса {response.status_code} для nm_id={nm_id}")

    except Exception as e:
        print(f"Ошибка при обработке nm_id={nm_id}: {e}")

# Построение сводной таблицы даже при ошибках
if not all_data.empty:
    df_pivot = all_data.pivot(index="nm_id", columns="wc_type", values="discount_value").reset_index()
    print('Данные по WB кошельку выгружены')
else:
    print("Нет данных по WB кошельку для создания сводной таблицы")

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


result_df = pd.DataFrame()

# Счетчики для логирования
missing_products = 0
missing_sizes = 0
missing_prices = 0
total_processed = 0

for nm_value in nm_list:
    params["nm"] = nm_value  # Подставляем значение nm
    response = requests.get(url, params=params)

    if response.status_code != 200:
        print(f"❌ Ошибка запроса nm={nm_value}: статус {response.status_code}")
        continue

    try:
        products = response.json().get('data', {}).get('products', [])
    except ValueError:
        print(f"❌ Ошибка парсинга JSON для nm={nm_value}")
        continue

    if not products:
        print(f"⚠️ Нет данных о продукте nm={nm_value}")
        missing_products += 1
        continue

    for card in products:
        sizes = card.get('sizes', [])
        if not sizes:
            print(f"⚠️ У продукта nm={nm_value} нет размеров")
            missing_sizes += 1
            continue

        for size in sizes:
            price_info = size.get('price')
            if not price_info:
                print(f"⚠️ У размера {size['optionId']} продукта nm={nm_value} нет цены")
                missing_prices += 1
                continue

            price_info.update({
                "nm_id": card['id'],
                "sizeid": size['optionId'],
                "subjectid": card['subjectId'],
                "name": card['name'],
                "rating": card['rating'],
                "feedbacks": card['feedbacks'],
                "pics": card['pics'],
                "basic": price_info['basic'] / 100,
                "product": price_info['product'] / 100,
                "total": price_info['total'] / 100,
                "logistics": price_info['logistics'] / 100,
                "return": price_info['return'] / 100
            })

            df = pd.DataFrame([price_info])
            result_df = pd.concat([result_df, df], ignore_index=True)
            total_processed += 1
            time.sleep(2)

print("\n🔍 Итоговый отчет:")
print(f"✅ Всего обработано товаров: {len(nm_list)}")
print(f"📦 Добавлено товаров в DataFrame: {total_processed}")
print(f"⚠️ Товаров без данных: {missing_products}")
print(f"⚠️ Товаров без размеров: {missing_sizes}")
print(f"⚠️ Размеров без цены: {missing_prices}")

df_pivot['nm_id'] = df_pivot['nm_id'].astype('int')

df_merge = result_df.merge(df_pivot, on ='nm_id', how ='left')

df_merge['actual_date'] = datetime.now()

df_merge.to_sql('price_from_front', engine, schema='products', if_exists='append', index=False)

def delete_old_paid_storage_records(engine):
    """
    Удаляет старые записи из таблицы reports.paid_storage, оставляя только последнюю запись для каждого поставщика и даты.

    :param engine: Экземпляр SQLAlchemy Engine для подключения к базе данных.
    """
    query = """
    DELETE FROM products.price_from_front a
    USING (
        SELECT sizeid,actual_date::date,  MAX(actual_date) AS max_update_time
        FROM products.price_from_front
        GROUP BY sizeid, actual_date::date
    ) AS latest
    WHERE a.sizeid = latest.sizeid
    and a.actual_date::date = latest.actual_date::date
      AND a.actual_date < latest.max_update_time;
    """
    with engine.begin() as connection:
        connection.execute(text(query))
    return print("Данные успешно обновлены")

delete_old_paid_storage_records(engine)


query = """
 select p.discountedprice::float as supplier_price,f.product as front_price, p.nmid, p.company as supplier , p.actual_date, p.discount::float,     
((1 - f.product::float / p.discountedprice::float) * 100)::int as spp_prc,p.sizeid::int
from products.prices p
join products.price_from_front f
on p.sizeid::int = f.sizeid and p.actual_date::date = f.actual_date::date
"""
with engine.begin() as connection:
    result = connection.execute(text(query))
    df = pd.DataFrame(result.fetchall(), columns=result.keys())

#df.to_excel(r'C:\Users\vivar\wb_baah\tasks\files_for_server/check_data.xlsx',index = False)
max_date = df['actual_date'].max()

df = df[df['actual_date']>=max_date]
df = df[df['sizeid']>0]
df = df[df['sizeid']!='']

print(df.isnull().sum())
print(df.dtypes)
spreadsheet = gc.open_by_key("1JeBCJUFMJ6FTWS1SrTDlhYoI9yspJkuF7VEUF1uRtoI")

# Открываем нужный лист
worksheet = spreadsheet.worksheet("Процент SPP")

# Загружаем DataFrame в Google Таблицу
set_with_dataframe(worksheet, df)