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
select *,
CASE
        WHEN supplier IN ('ИП Барышева Анастасия Михайловна', 'ИП Дедерер М.А.','ИП Мелешкова О.В','ИП Сергеев М.Э') THEN "Чистая сумма WB реализовал Товар Пр" * 0.06
        WHEN supplier IN ('ИП Кобрина') THEN "Чистая сумма WB реализовал Товар Пр" * 0.04
        else "Чистая сумма WB реализовал Товар Пр" * 0.01  -- если поставщик не попадает ни в одну из групп
    end as "Налог",
    "Чистое количество продаж" *50 as "Фуллфилмент",
"Маржа" - 
    CASE
        WHEN supplier IN ('ИП Барышева Анастасия Михайловна', 'ИП Дедерер М.А.','ИП Мелешкова О.В','ИП Сергеев М.Э') THEN "Чистая сумма WB реализовал Товар Пр" * 0.06
        WHEN supplier IN ('ИП Кобрина') THEN "Чистая сумма WB реализовал Товар Пр" * 0.04
        else "Чистая сумма WB реализовал Товар Пр" * 0.01  -- если поставщик не попадает ни в одну из групп
    END - "Чистое количество продаж" *50 as "ЧФР",
    "Маржа"/ NULLIF("Чистая сумма WB реализовал Товар Пр", 0) as "Рентабельность по марже",
("Маржа" - 
    CASE
        WHEN supplier IN ('ИП Барышева Анастасия Михайловна', 'ИП Дедерер М.А.','ИП Мелешкова О.В','ИП Сергеев М.Э') THEN "Чистая сумма WB реализовал Товар Пр" * 0.06
        WHEN supplier IN ('ИП Кобрина') THEN "Чистая сумма WB реализовал Товар Пр" * 0.04
        else "Чистая сумма WB реализовал Товар Пр" * 0.01  -- если поставщик не попадает ни в одну из групп
    END - "Чистое количество продаж" *50)/ NULLIF("Чистая сумма WB реализовал Товар Пр", 0) as "Рентабельность по ЧФР"
     from reports.dynamic_table_for_abc_step_1
"""
with engine.begin() as connection:
    result = connection.execute(text(query))
    df = pd.DataFrame(result.fetchall(), columns=result.keys())

query = """
 select * from products.card_list frv 
"""
with engine.begin() as connection:
    result = connection.execute(text(query))
    all_cards = pd.DataFrame(result.fetchall(), columns=result.keys())
all_cards.rename(columns = {'nmid':'nm_id','vendorcode':'Артикул поставщика','title':'name'}, inplace = True)
all_cards.drop_duplicates(subset='nm_id', inplace = True)
all_cards['nm_id'] = all_cards['nm_id'].astype(int)


query = """
 select * from products.cost_price 
"""
with engine.begin() as connection:
    result = connection.execute(text(query))
    cost_price = pd.DataFrame(result.fetchall(), columns=result.keys())

cost_price.rename(columns = {'Код номенклатуры':'nm_id'}, inplace = True)
cost_price.drop_duplicates(subset='nm_id', inplace = True)

print(cost_price.columns)

def assign_grade(column):
    if column >= 0.30:
        return 'A'
    elif 0.15 <= column < 0.30:
        return 'B'
    else:
        return 'C'

# Создаем новый столбец с результатами
df['ABC по марже'] = df['Рентабельность по марже'].apply(assign_grade)
df['ABC по ЧФР'] = df['Рентабельность по ЧФР'].apply(assign_grade)

df_merge = df.merge(all_cards[['nm_id', 'Артикул поставщика', 'name','subjectname']], on='nm_id', how='left')
df_merge = df_merge.merge(cost_price[['nm_id', 'supplier_type']], on='nm_id', how='left')
df_merge['supplier_type'] = df_merge['supplier_type'].replace({'для АВС \(': '', '\)': ''}, regex=True)



df_merge = df_merge[['year_month', 'nm_id','subjectname', 'supplier', 'Чистое количество продаж',
       'Чистая сумма WB реализовал Товар Пр', 'Чистая сумма К перечислению',
       'Логистика', 'Штрафы', 'Платная приемка', 'Платное хранение',
       'Расходы на рекламу', 'Себестоимость', 'Себестоимость сумма', 'Маржа',
       'Налог', 'Фуллфилмент', 'ЧФР', 'Рентабельность по марже',
       'Рентабельность по ЧФР','name', 'supplier_type','Артикул поставщика','ABC по марже', 'ABC по ЧФР']]

df_merge.to_excel('check_data.xlsx', index=False)
# spreadsheet = gc.open_by_key("1JeBCJUFMJ6FTWS1SrTDlhYoI9yspJkuF7VEUF1uRtoI")

# # Открываем нужный лист
# worksheet = spreadsheet.worksheet("abc_analyst")

# # Загружаем DataFrame в Google Таблицу
# set_with_dataframe(worksheet, df_merge)