select o.nmid, o.srid, o.warehousename, o.date, coalesce(cfi.deliverytype,o.warehousetype) as delivery_type,
case 
	when coalesce(cfi.deliverytype,o.warehousetype) ='edbs' then 'Склад продавца - везу самостоятельно до клиента экспресс'
	when coalesce(cfi.deliverytype,o.warehousetype) ='fbs' then 'Склад продавца — везу на склад WB'
	when coalesce(cfi.deliverytype,o.warehousetype) ='dbs' then 'Склад продавца - везу самостоятельно до клиента/ Склад продавца - Курьером WB'
	when coalesce(cfi.deliverytype,o.warehousetype) ='wbgo' then 'Склад продавца - везу самостоятельно до клиента/ Склад продавца - Курьером WB'
	when coalesce(cfi.deliverytype,o.warehousetype) ='Склад WB' then 'Склад WB'
end
as delivery_description
from reports.orders o 
left join supplies.corrected_fbs_incomes cfi 
on o.srid = cfi.rid
where o.date>='2025-01-01'


select * from reports.orders o 
where o.nmid =168474385
and srid ='6798718576524241726.0.0'
order by date desc



select * from reports.detail_finance_reports dfr 
where srid ='6798718576524241726.0.0'