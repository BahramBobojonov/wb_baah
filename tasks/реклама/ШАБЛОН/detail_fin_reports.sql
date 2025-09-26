select supplier, realizationreport_id,  date_from, date_to from reports.detail_finance_reports dfr 
where date_from >=(SELECT max(date_from) FROM reports.detail_finance_reports dfr)
and lower(bonus_type_name) ='оказание услуг «вб.продвижение»'
