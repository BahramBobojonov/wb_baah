select supplier, realizationreport_id,  date_from, date_to from reports.detail_finance_reports dfr 
where date_from >='2025-01-06'
and bonus_type_name ='Оказание услуг «ВБ.Продвижение»'
