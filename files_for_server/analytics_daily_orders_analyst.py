#!/usr/bin/env python3

import requests
import pandas as pd
import gspread
from datetime import datetime, timedelta
from sqlalchemy import create_engine, text
import time
import numpy as np

engine = create_engine('postgresql://bahram:Dadajonim99@94.103.84.245:5432/wb_baah')

query = """
 select * from reports.finance_report_view frv 
"""
with engine.begin() as connection:
    result = connection.execute(text(query))
    finance_report_view = pd.DataFrame(result.fetchall(), columns=result.keys())


finance_report_view['Себестоимость сумма'] = finance_report_view['Себестоимость сумма'].astype('float')

cols_to_check = [
    "Количество продаж", "Количество возвратов", "К перечислению(продажи)", "К перечислению(возвраты)",
    "WB реализовал(Продажа)", "WB реализовал(Возврат)", "Логистика", "Штрафы",
    "Реклама", "Платная приемка", "Платное хранение", "Себестоимость сумма"
]

# Фильтрация строк, где хотя бы один из этих столбцов не равен 0
filtered_df = finance_report_view[(finance_report_view[cols_to_check] != 0).any(axis=1)]

query = """
 select * from reports.daily_product_summary_mv dpsm   
"""
with engine.begin() as connection:
    result = connection.execute(text(query))
    df_daily_product_summary = pd.DataFrame(result.fetchall(), columns=result.keys())


query = """
WITH last_date AS (
    SELECT supplier, MAX(date_from) AS max_date
    FROM reports.detail_finance_reports
    GROUP BY supplier
)
SELECT dfr.*
FROM reports.detail_finance_reports dfr
JOIN last_date ld ON dfr.supplier = ld.supplier AND dfr.date_from = ld.max_date

"""
with engine.begin() as connection:
    result = connection.execute(text(query))
    df = pd.DataFrame(result.fetchall(), columns=result.keys())




df['delivery_rub'] = df['delivery_rub'].replace('.',',')
df['delivery_rub'] = df['delivery_rub'].astype('float')
df_delivery =df[df['delivery_rub']!=0]
df_delivery_groupped = df_delivery.groupby('nm_id')['delivery_rub'].median().reset_index()



df['commission_percent'] = df['commission_percent'].replace('.',',')
df['commission_percent'] = df['commission_percent'].astype('float')
df['commission_percent'] = df['commission_percent'].astype(float)
df_commission = df[df['commission_percent'] > 0].copy()
df_commission['commission_value'] = np.where(
    df_commission['commission_percent'] > 1,
    df_commission['commission_percent'] / 100,
    df_commission['commission_percent']
)
df_commission_groupped = df_commission.groupby('nm_id')['commission_value'].median().reset_index()



df['acquiring_fee'] = df['acquiring_fee'].replace('.',',')
df['acquiring_fee'] = df['acquiring_fee'].astype('float')
df_acquiring = df[df['acquiring_fee']>0]
df_acquiring_groupped = df_acquiring.groupby('nm_id')['acquiring_fee'].median().reset_index()


df['ppvz_spp_prc'] = df['ppvz_spp_prc'].replace('.',',')
df['ppvz_spp_prc'] = df['ppvz_spp_prc'].astype('float')
df_spp = df[df['ppvz_spp_prc']>0]
df_spp_groupped = df_spp.groupby('nm_id')['ppvz_spp_prc'].median().reset_index()


df[['retail_amount', 'ppvz_spp_prc', 'retail_price_withdisc_rub']] = df[['retail_amount', 'ppvz_spp_prc', 'retail_price_withdisc_rub']].astype(float)

df_wb_wallet= df[df['retail_amount'] > 0].copy()

df_wb_wallet['spp_rub'] = (df_wb_wallet['retail_amount'] * df_wb_wallet['ppvz_spp_prc'])
df_wb_wallet[['retail_amount', 'ppvz_spp_prc', 'retail_price_withdisc_rub','spp_rub']]

df_wb_wallet['wb_wallet_rub'] = df_wb_wallet['retail_price_withdisc_rub']-df_wb_wallet['spp_rub']-df_wb_wallet['retail_amount']


df_wb_wallet_groupped = df_wb_wallet.groupby('nm_id')['wb_wallet_rub'].median()

df_daily_product_summary.rename(columns={'nmid':'nm_id', 'supplier_name':'supplier'}, inplace=True)

print(df_daily_product_summary.shape)
df_merge = df_daily_product_summary.merge(df_delivery_groupped, on='nm_id',how='left')
df_merge['delivery_rub'] = df_merge['delivery_rub'].fillna(df_delivery['delivery_rub'].median())
print(df_merge.shape)

print(df_merge.shape)
df_merge = df_merge.merge(df_commission_groupped, on='nm_id',how='left')
df_merge['commission_value'] = df_merge['commission_value'].fillna(df_commission['commission_value'].median())
print(df_merge.shape)

print(df_merge.shape)
df_merge = df_merge.merge(df_acquiring_groupped, on='nm_id',how='left')
df_merge['acquiring_fee'] = df_merge['acquiring_fee'].fillna(df_acquiring['acquiring_fee'].median())
print(df_merge.shape)

print(df_merge.shape)
df_merge = df_merge.merge(df_spp_groupped, on='nm_id',how='left')
df_merge['ppvz_spp_prc'] = df_merge['ppvz_spp_prc'].fillna(df_spp['ppvz_spp_prc'].median())
print(df_merge.shape)


print(df_merge.shape)
df_merge = df_merge.merge(df_wb_wallet_groupped, on='nm_id',how='left')
df_merge['wb_wallet_rub'] = df_merge['wb_wallet_rub'].fillna(df_wb_wallet['wb_wallet_rub'].median())
print(df_merge.shape)


df_merge['delivery_sum'] = df_merge['delivery_rub']*df_merge['orders_count']


df_merge['spp_rub'] = df_merge['pricewithdisc_sum_sales'] * df_merge['ppvz_spp_prc']



df_merge['pricewithdisc_sum_sales_after_spp'] = (df_merge['pricewithdisc_sum_sales'] *(1 - df_merge['ppvz_spp_prc']))
df_merge['pricewithdisc_sum_sales_after_spp_returns'] = (df_merge['pricewithdisc_sum_returns'] *(1 - df_merge['ppvz_spp_prc']))



df_merge['retail_amount_calc'] = np.where(
    df_merge['pricewithdisc_sum_sales_after_spp'] > 0,
    df_merge['pricewithdisc_sum_sales_after_spp'] - df_merge['wb_wallet_rub'],
    0 # Можно оставить NaN или задать другое значение по умолчанию
)


df_merge['retail_amount_calc_returns'] = np.where(
    df_merge['pricewithdisc_sum_sales_after_spp_returns'] != 0,
    df_merge['pricewithdisc_sum_sales_after_spp_returns'],
    0 # Можно оставить NaN или задать другое значение по умолчанию
)

df_merge['ppvz_for_pay_calc'] = (df_merge['retail_amount_calc'] *(1 - df_merge['commission_value']))


df_merge['ppvz_for_pay_calc_returns'] = (df_merge['retail_amount_calc_returns'] *(1 - df_merge['commission_value']))


df_merge['ppvz_for_pay_calc'] = np.where(
    df_merge['ppvz_for_pay_calc'] > 0,
    df_merge['retail_amount_calc'] - df_merge['acquiring_fee'],
    0 # Можно оставить NaN или задать другое значение по умолчанию
)

df_merge['ppvz_for_pay_calc_returns'] = np.where(
    df_merge['ppvz_for_pay_calc_returns'] != 0,
    df_merge['ppvz_for_pay_calc_returns'] + df_merge['acquiring_fee'],
    0 # Можно оставить NaN или задать другое значение по умолчанию
)

df_merge['commission_rub'] = df_merge['ppvz_for_pay_calc'] * df_merge['commission_value']

df_merge['cost_price'] = df_merge['cost_price'].astype('float')

df_merge['cost_price_sum'] = df_merge['orders_count']* df_merge['cost_price']

df_merge['Налог'] = df_merge['retail_amount_calc'] * df_merge['supplier'].apply(
    lambda x: 0.06 if x in ['ИП Барышева Анастасия Михайловна', 'ИП Дедерер М.А.', 'ИП Мелешкова О.В', 'ИП Сергеев М.Э']
    else 0.04 if x == 'ИП Кобрина'
    else 0.01
)


df_melted = df_merge.melt(id_vars=['date', 'supplier', 'nm_id'], 
                     var_name='metric', 
                     value_name='value')



# Словарь с новыми названиями столбцов
rename_dict = {
    "supplier_name": "supplier",
    "orders_count": "Количество заказов",
    "pricewithdisc_sum_orders": "pricewithdisc_sum_orders",
    "sales_count": "Количество продаж",
    "pricewithdisc_sum_sales": "pricewithdisc_sum_sales",
    "returns_count": "Количество возвратов",
    "pricewithdisc_sum_returns": "pricewithdisc_sum_returns",
    "adv_sum": "Реклама",
    "acceptance_sum": "Платная приемка",
    "paidstorage_sum": "Платное хранение",
    "commission_value": "Процент комиссии",
    "acquiring_fee": "Процент эквайринга",
    "ppvz_spp_prc": "Процент SPP",
    "wb_wallet_rub": "Скидка WB Wallet",
    "delivery_sum": "Логистика",
    "spp_rub": "Сумма SPP",
    "retail_amount_calc": "WB реализовал(Продажа)",
    "ppvz_for_pay_calc": "К перечислению(продажи)",
    "commission_rub": "Сумма комиссии",
    "cost_price_sum": "Себестоимость сумма",
    "margin": "Маржа",
    "net_profit": "Прибыль",
    "ppvz_for_pay_calc_returns": "К перечислению(возвраты)",
    "retail_amount_calc_returns": "WB реализовал(Возврат)"
}

# Переименовываем столбцы
df_merge.rename(columns=rename_dict, inplace=True)

finance_report_view['source'] = 'finance_report_view'

df_merge['source'] = 'daily_orders'

max_sale_dt = pd.to_datetime(df['date_to'].max())

finance_report_view['date'] = pd.to_datetime(finance_report_view['date'])  # Приводим к Timestamp
finance_report_view = finance_report_view[finance_report_view['date'] <= max_sale_dt]


df_merge['date'] = pd.to_datetime(df_merge['date'])

df_merge_need = df_merge.copy()

df_merge = df_merge[df_merge['date'] > max_sale_dt]

df_result_concat = pd.concat([finance_report_view, df_merge], ignore_index=True)

df_result_concat.drop(columns=['total_deduction','delivery_rub','pricewithdisc_sum_sales_after_spp','pricewithdisc_sum_sales_after_spp_returns', 'Количество заказов',
       'pricewithdisc_sum_orders'], inplace=True)

df_result_concat.loc[df_result_concat['WB реализовал(Возврат)'].astype('float')  < 0, 'WB реализовал(Возврат)'] *= -1
df_result_concat.loc[df_result_concat['К перечислению(возвраты)'].astype('float') < 0, 'К перечислению(возвраты)'] *= -1


df_result_concat['Штрафы'] = df_result_concat['Штрафы'].fillna(0)


df_result_concat['margin'] = df_result_concat['К перечислению(продажи)'].astype('float') - df_result_concat['К перечислению(возвраты)'].astype('float') - df_result_concat['Себестоимость сумма'].astype('float') - df_result_concat['Логистика'].astype('float') - df_result_concat['Платное хранение'].astype('float') - df_result_concat['Платная приемка'].astype('float') - df_result_concat['Реклама'].astype('float') - df_result_concat['Штрафы'].astype('float') 


df_result_concat['Налог'] = df_result_concat['WB реализовал(Продажа)'] * df_result_concat['supplier'].apply(
    lambda x: 0.06 if x in ['ИП Барышева Анастасия Михайловна', 'ИП Дедерер М.А.', 'ИП Мелешкова О.В', 'ИП Сергеев М.Э']
    else 0.04 if x == 'ИП Кобрина'
    else 0.01
)


df_result_concat['net_profit'] = df_result_concat['margin'] - df_result_concat['Налог']


df_daily_product_summary['date'] = pd.to_datetime(df_daily_product_summary['date'])

df_daily_product_summary_orders = df_daily_product_summary.groupby(['date', 'nm_id','supplier'])[['orders_count','pricewithdisc_sum_orders']].sum().reset_index()

df_result_concat = df_result_concat.merge(df_daily_product_summary_orders[['date', 'nm_id','supplier', 'orders_count', 'pricewithdisc_sum_orders']], on =['date', 'nm_id'], how ='outer')


df_result_concat['supplier'] = df_result_concat['supplier_x'].fillna(df_result_concat['supplier_y'])

df_result_concat.drop(columns = ['supplier_x','supplier_y'], inplace = True)


df_result_concat['date_update'] = datetime.now()
print(df_result_concat['date_update'].max())


df_result_concat.to_sql('daily_orders_analyst', engine, schema='analytics', if_exists='replace', index=False)