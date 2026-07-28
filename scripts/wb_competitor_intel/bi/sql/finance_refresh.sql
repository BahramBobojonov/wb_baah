\set ON_ERROR_STOP on

\i /opt/wb-bi/sql/all_cabinets_schema.sql

BEGIN;

TRUNCATE TABLE stg.finance_report_factoids;
TRUNCATE TABLE stg.finance_orders_period;

\copy stg.finance_report_factoids (cabinet, report_id, report_type, date_from, date_to, create_date, currency, finance_list_status, document_status, sales_qty, sales_amount, realization_before_spp, to_transfer, logistics, advertising, storage, paid_acceptance, other_deductions, penalties, wb_reward_total, actual_commission, nominal_commission, acquiring, marketplace_discount, loyalty_compensation_points, compensation_without_points, loyalty_commission_change, cost_of_goods_sold, taxes, tax_base, net_profit, missing_cost_rows, external_expenses, source_snapshot_ts) FROM '/opt/wb-bi/import/finance_report_factoids.csv' WITH (FORMAT csv, HEADER true, ENCODING 'UTF8', NULL '')
\copy stg.finance_orders_period (cabinet, date_from, date_to, orders_qty, orders_amount, source_snapshot_ts) FROM '/opt/wb-bi/import/finance_orders_period.csv' WITH (FORMAT csv, HEADER true, ENCODING 'UTF8', NULL '')

TRUNCATE TABLE raw.finance_report_factoids;
TRUNCATE TABLE raw.finance_orders_period;
INSERT INTO raw.finance_report_factoids SELECT * FROM stg.finance_report_factoids;
INSERT INTO raw.finance_orders_period SELECT * FROM stg.finance_orders_period;

DELETE FROM fct.finance_report_factoids f
USING stg.finance_report_factoids s
WHERE f.cabinet = s.cabinet AND f.report_id = s.report_id;
INSERT INTO fct.finance_report_factoids SELECT * FROM stg.finance_report_factoids;

DELETE FROM fct.finance_orders_period f
USING stg.finance_orders_period s
WHERE f.cabinet = s.cabinet
  AND f.date_from = s.date_from
  AND f.date_to = s.date_to;
INSERT INTO fct.finance_orders_period SELECT * FROM stg.finance_orders_period;

ANALYZE raw.finance_report_factoids;
ANALYZE raw.finance_orders_period;
ANALYZE fct.finance_report_factoids;
ANALYZE fct.finance_orders_period;
COMMIT;
