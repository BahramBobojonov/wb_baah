import datetime
import time
import gspread
import warnings
warnings.filterwarnings('ignore')
import json
import pandas as pd
import requests


class WildberriesUpdate:
    def __init__(self):
        today = datetime.datetime.today()
        days_until_sunday = (today.weekday() - 6) % 7
        last_sunday = today - datetime.timedelta(days=days_until_sunday)
        monday = last_sunday - datetime.timedelta(days=6)
        self.dateFrom = monday.date()
        self.dateTo = last_sunday.date()
        pass

    def main(self):
        df_investors = self.get_sheet_data(key="15thyGyoR3qUud50Z1L7nwaN6aNob6rqwF4qA4w1UfnQ")
        # global gldf_investors
        # gldf_investors = df_investors
        df_investors = df_investors[(df_investors['API ключ'] != '')&(df_investors['API ключ'] != None)]
        df_group = self.report_export(df_investors = df_investors)
        return df_group
        

    def report_export(self, df_investors):
        for i in range(len(df_investors)):
            api_stat_token = df_investors.iloc[i]['API ключ']
            legal_entity = df_investors.iloc[i]['Имя Юрлица']
            # создание параметра авторизации
            headers = {
                'Authorization': api_stat_token}
            # Запрос к серверу
            response = requests.get('https://statistics-api.wildberries.ru/api/v3/supplier/reportDetailByPeriod',
                                    headers=headers,
                                    params={"dateFrom":self.dateFrom, "dateTo":self.dateTo, 'rrdid':0})
            # Экспорт данных в Пандас
            jdata = json.loads(response.text)
            df_report = pd.DataFrame(jdata)
            # global gldf_report
            # gldf_report = df_report
            # Группировка и получение индексов
            df_grouped, index_dict = self.group_report(df_report=df_report)
            # global gldf_grouped
            # gldf_grouped = df_grouped
            # Запись данных
            start_date = self.dateFrom
            to_date = self.dateTo
            self.record_data(index_dict=index_dict,df_grouped=df_grouped,key="1CqiTBg2pp0JyVk1RCcvvSF_c2s22EmwTCO4yZeobILE",\
                             sheet_index=0,legal_entity=legal_entity, start_date=start_date, to_date=to_date)

    def group_report(self,df_report):
        # Group data
        df_grouped = df_report.groupby(by=["sa_name",'nm_id',"doc_type_name","supplier_oper_name",])\
        [['quantity','retail_amount','retail_price_withdisc_rub',
        'ppvz_for_pay', 'delivery_amount',
        'return_amount', 'delivery_rub',
        'penalty', 'additional_payment','storage_fee', 'deduction']]\
        .sum(numeric_only=True)
        # Get indexes
        index_dict = {}
        for index in df_grouped.index.to_list():
            if index[0] not in index_dict.keys():
                subdict = {}
                subsubdict = {}
                fourth_index_list = (index[3],)
                subsubdict[index[2]] = fourth_index_list
                subdict[index[1]] = subsubdict
                index_dict[index[0]] = subdict
            elif index[2] not in index_dict[index[0]][index[1]].keys():
                fourth_index_list = (index[3],)
                index_dict[index[0]][index[1]][index[2]] = fourth_index_list
            elif index[3] not in index_dict[index[0]][index[1]][index[2]]:
                fourth_index_list = fourth_index_list + (index[3],)
                index_dict[index[0]][index[1]][index[2]] = fourth_index_list
        return df_grouped, index_dict

    def get_sheet_data(self, key):
        # json file for our account in ~/.config/gspread/
        gc = gspread.service_account()
        worksheet = gc.open_by_key(key).sheet1
        df = pd.DataFrame(worksheet.get_all_records())
        return df
    
    def record_data(self, index_dict, df_grouped, key, sheet_index, legal_entity, start_date, to_date):
        # Получение рабочего листа и ячейки
        gc = gspread.service_account()
        rec_wsh = gc.open_by_key(key).get_worksheet(sheet_index)
        row_num = len(rec_wsh.get_all_records()) + 2

        # Обработка и вывод
        for firind in index_dict.keys():
            # Создаем все нужные переменные сразу и обнуляем их
            cnt = 0
            cnt_ret = 0
            sold_amount = 0
            got_amount = 0
            ret_sold_amount = 0
            ret_amount = 0
            price_with_disc = 0
            ret_price_with_disc = 0
            fees = 0
            logistics = 0
            logistics_cashback = 0

            # Цикл обработки инфо одного товара
            secind = next(iter(index_dict[firind].keys()))
            for thirdind in index_dict[firind][secind]:
                if thirdind.lower() == "возврат":
                    for frthind in index_dict[firind][secind][thirdind]:
                        if frthind.lower() == "возврат":
                            cnt_ret += round(df_grouped.loc[(firind, secind, thirdind, frthind)]["quantity"])
                            ret_sold_amount += df_grouped.loc[(firind, secind, thirdind, frthind)]['retail_amount']
                            ret_price_with_disc += df_grouped.loc[(firind, secind, thirdind, frthind)]['retail_price_withdisc_rub']
                            ret_amount += df_grouped.loc[(firind, secind, thirdind, frthind)]['ppvz_for_pay']
                        elif frthind.lower() == "частичная компенсация брака":
                            cnt_ret += round(df_grouped.loc[(firind, secind, thirdind, frthind)]["quantity"])
                            ret_sold_amount += df_grouped.loc[(firind, secind, thirdind, frthind)]['retail_amount']
                            ret_price_with_disc += df_grouped.loc[(firind, secind, thirdind, frthind)]['retail_price_withdisc_rub']
                            ret_amount += df_grouped.loc[(firind, secind, thirdind, frthind)]['ppvz_for_pay']
                        elif frthind.lower() == "авансовая оплата за товар без движения":
                            cnt += round(df_grouped.loc[(firind, secind, thirdind, frthind)]["quantity"])
                            ret_sold_amount += df_grouped.loc[(firind, secind, thirdind, frthind)]['retail_amount']
                            ret_price_with_disc += df_grouped.loc[(firind, secind, thirdind, frthind)]['retail_price_withdisc_rub']
                            ret_amount += df_grouped.loc[(firind, secind, thirdind, frthind)]['ppvz_for_pay']
                        elif frthind.lower() == "сторно продаж":
                            cnt_ret += round(df_grouped.loc[(firind, secind, thirdind, frthind)]["quantity"])
                            ret_sold_amount += df_grouped.loc[(firind, secind, thirdind, frthind)]['retail_amount']
                            ret_price_with_disc += df_grouped.loc[(firind, secind, thirdind, frthind)]['retail_price_withdisc_rub']
                            ret_amount += df_grouped.loc[(firind, secind, thirdind, frthind)]['ppvz_for_pay']
                        elif frthind.lower() == "корректная продажа":
                            cnt_ret += round(df_grouped.loc[(firind, secind, thirdind, frthind)]["quantity"])
                            ret_sold_amount += df_grouped.loc[(firind, secind, thirdind, frthind)]['retail_amount']
                            ret_price_with_disc += df_grouped.loc[(firind, secind, thirdind, frthind)]['retail_price_withdisc_rub']
                            ret_amount += df_grouped.loc[(firind, secind, thirdind, frthind)]['ppvz_for_pay']
                elif thirdind.lower() == '':
                    for frthind in index_dict[firind][secind][thirdind]:
                        if frthind.lower() == "логистика":
                            logistics += df_grouped.loc[(firind, secind, thirdind, frthind)]['delivery_rub']
                        elif frthind.lower() == "штраф" or frthind.lower() == "штрафы":
                                fees += df_grouped.loc[(firind, secind, thirdind, frthind)]["penalty"]
                        elif frthind.lower() == "возмещение издержек по перевозке":
                            logistics_cashback += df_grouped.loc[(firind, secind, thirdind, frthind)]['ppvz_for_pay']
                        elif frthind.lower() == "удержание":
                            fees += df_grouped.loc[(firind, secind, thirdind, frthind)]["deduction"]
                        elif frthind.lower() == "хранение":
                            logistics += df_grouped.loc[(firind, secind, thirdind, frthind)]['storage_fee']
                elif thirdind.lower() == "продажа":
                    for frthind in index_dict[firind][secind][thirdind]:
                        if frthind.lower() == "возмещение издержек по перевозке":
                            logistics_cashback += df_grouped.loc[(firind, secind, thirdind, frthind)]['ppvz_for_pay']
                        elif frthind.lower() == 'компенсация подмененного товара':
                            cnt += round(df_grouped.loc[(firind, secind, thirdind, frthind)]["quantity"])
                            sold_amount += df_grouped.loc[(firind, secind, thirdind, frthind)]['retail_amount']
                            price_with_disc += df_grouped.loc[(firind, secind, thirdind, frthind)]['retail_price_withdisc_rub']
                            got_amount += df_grouped.loc[(firind, secind, thirdind, frthind)]['ppvz_for_pay']
                        elif frthind.lower() == "корректная продажа":
                            cnt += round(df_grouped.loc[(firind, secind, thirdind, frthind)]["quantity"])
                            sold_amount += df_grouped.loc[(firind, secind, thirdind, frthind)]['retail_amount']
                            price_with_disc += df_grouped.loc[(firind, secind, thirdind, frthind)]['retail_price_withdisc_rub']
                            got_amount += df_grouped.loc[(firind, secind, thirdind, frthind)]['ppvz_for_pay']
                        elif frthind.lower() == "логистика":
                            logistics += df_grouped.loc[(firind, secind, thirdind, frthind)]['delivery_rub']
                        elif frthind.lower() == "продажа":
                            cnt += round(df_grouped.loc[(firind, secind, thirdind, frthind)]["quantity"])
                            sold_amount += df_grouped.loc[(firind, secind, thirdind, frthind)]['retail_amount']
                            price_with_disc += df_grouped.loc[(firind, secind, thirdind, frthind)]['retail_price_withdisc_rub']
                            got_amount += df_grouped.loc[(firind, secind, thirdind, frthind)]['ppvz_for_pay']
                        elif frthind.lower() == "штраф" or frthind.lower() == "штрафы":
                            fees += df_grouped.loc[(firind, secind, thirdind, frthind)]["penalty"]
                        elif frthind.lower() == "сторно продаж":
                            cnt += round(df_grouped.loc[(firind, secind, thirdind, frthind)]["quantity"])
                            sold_amount += df_grouped.loc[(firind, secind, thirdind, frthind)]['retail_amount']
                            price_with_disc += df_grouped.loc[(firind, secind, thirdind, frthind)]['retail_price_withdisc_rub']
                            got_amount += df_grouped.loc[(firind, secind, thirdind, frthind)]['ppvz_for_pay']
                        elif frthind.lower() == "частичная компенсация брака":
                            cnt += round(df_grouped.loc[(firind, secind, thirdind, frthind)]["quantity"])
                            sold_amount += df_grouped.loc[(firind, secind, thirdind, frthind)]['retail_amount']
                            price_with_disc += df_grouped.loc[(firind, secind, thirdind, frthind)]['retail_price_withdisc_rub']
                            got_amount += df_grouped.loc[(firind, secind, thirdind, frthind)]['ppvz_for_pay']
                        elif frthind.lower() == "авансовая оплата за товар без движения":
                            cnt += round(df_grouped.loc[(firind, secind, thirdind, frthind)]["quantity"])
                            sold_amount += df_grouped.loc[(firind, secind, thirdind, frthind)]['retail_amount']
                            price_with_disc += df_grouped.loc[(firind, secind, thirdind, frthind)]['retail_price_withdisc_rub']
                            got_amount += df_grouped.loc[(firind, secind, thirdind, frthind)]['ppvz_for_pay']

            row = [start_date, to_date, legal_entity, firind, secind, round(cnt,2), round(cnt_ret), round(price_with_disc,2), round(ret_price_with_disc,2), round(sold_amount,2), round(ret_sold_amount,2), round(got_amount,2), round(ret_amount,2), round(logistics-logistics_cashback,2), round(fees,2)]
            for col_num, val in enumerate(row):
                rec_wsh.update_cell(row_num, col_num+1, str(val))
#                print(col_num, row_num, end=" ")
            row_num += 1
            time.sleep(20)
        time.sleep(20)

if __name__ == "__main__":
    wb = WildberriesUpdate()
    wb.main()