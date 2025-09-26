CREATE VIEW reports.finance_report_view as WITH cte_sales AS (
         SELECT dfr.nm_id,
            dfr.supplier,
            count(DISTINCT dfr.srid) FILTER (WHERE dfr.quantity = 1 AND lower(dfr.doc_type_name) = 'продажа'::text ) AS "Продажа",
            count(DISTINCT dfr.srid) FILTER (WHERE dfr.quantity = 1 AND lower(dfr.doc_type_name) = 'возврат'::text) AS "Возврат",
            sum(dfr.ppvz_for_pay::double precision) FILTER (WHERE lower(dfr.doc_type_name) = 'продажа'::text) AS "К перечислению(продажи)",
            sum(dfr.ppvz_for_pay::double precision) FILTER (WHERE lower(dfr.doc_type_name) = 'возврат'::text ) AS "К перечислению(возвраты)",
            sum(dfr.delivery_rub::double precision) AS "Логистика",
            sum(dfr.penalty::double precision) AS "Штрафы",
            sum(dfr.retail_amount::double precision) FILTER (WHERE lower(dfr.doc_type_name) = 'продажа'::text ) AS "WB реализовал(Продажа)",
            sum(dfr.retail_amount::double precision) FILTER (WHERE lower(dfr.doc_type_name) = 'возврат'::text ) AS "WB реализовал(Возврат)",
            sale_dt::date as date
           FROM reports.detail_finance_reports dfr
          WHERE dfr.sale_dt::date >= '2024-12-01'
          GROUP BY dfr.nm_id, dfr.supplier, sale_dt::date)
        , cte_acceptance AS (
         SELECT sum(t.acceptance_sum) AS acceptance_sum,
            t.nmid,
            t.supplier,
            t.date::date
           FROM ( SELECT a.supplier,
                    a.nmid,
                    a."shkсreatedate" AS date,
                    sum(a.total) AS acceptance_sum
                   FROM reports.acceptance a
                  GROUP BY a.nmid, a."shkсreatedate", a.supplier
                 HAVING sum(a.total) > 0::double precision
                UNION ALL
                 SELECT cfi.supplier,
                    cfi.nmid,
                    cfi.createdat::date AS date,
                    sum(cfi.scanprice) AS acceptance_sum
                   FROM supplies.corrected_fbs_incomes cfi
                  WHERE cfi.scanprice >= 0::double precision AND cfi.scanprice IS NOT NULL AND cfi.scanprice <> 'NaN'::double precision
                  GROUP BY cfi.nmid, cfi.createdat, cfi.supplier
                 HAVING sum(cfi.scanprice) > 0::double precision) t
          WHERE t.date >= '2024-12-01'::date
          GROUP BY t.nmid, t.supplier, t.date)
        , cte_paid_storage AS (
         SELECT ps_1.nmid AS nm_id,
            ps_1.supplier,
            sum(ps_1.warehouseprice) AS paidstorage_sum,
            ps_1.date
           FROM reports.paid_storage ps_1
          WHERE ps_1.date >= '2024-12-01'::date
          GROUP BY ps_1.nmid, ps_1.supplier, ps_1.date
        ), cte_cost_price AS (
         SELECT cost_price_1."Код номенклатуры" AS nm_id,
            sum(cost_price_1."Себестоимость") AS cost_price
           FROM products.cost_price cost_price_1
          GROUP BY cost_price_1."Код номенклатуры"
        ),
        adv_data as (select nm_id,sale_dt,supplier,  sum(deduction) as adv_sum from reports.adv_fin_report afr 
group by nm_id ,sale_dt,supplier
)
 SELECT sales.date,
    COALESCE(sales.nm_id, acceptance.nmid, storage.nm_id, ad.nm_id::int) AS nm_id,
    COALESCE(sales.supplier, acceptance.supplier, storage.supplier, ad.supplier) AS supplier,
    COALESCE(sales."Продажа", 0::bigint) AS "Количество продаж",
    COALESCE(sales."Возврат", 0::bigint) AS "Количество возвратов",
    COALESCE(sales."К перечислению(продажи)", 0::double precision) AS "К перечислению(продажи)",
    COALESCE(sales."К перечислению(возвраты)", 0::double precision) AS "К перечислению(возвраты)",
    COALESCE(sales."WB реализовал(Продажа)", 0::double precision) AS "WB реализовал(Продажа)",
    COALESCE(sales."WB реализовал(Возврат)", 0::double precision) AS "WB реализовал(Возврат)",
    COALESCE(sales."Логистика", 0::double precision) AS "Логистика",
    COALESCE(sales."Штрафы", 0::double precision) AS "Штрафы",
    COALESCE(ad.adv_sum,0) as "Реклама",
    COALESCE(acceptance.acceptance_sum, 0::double precision) AS "Платная приемка",
    COALESCE(storage.paidstorage_sum, 0::double precision) AS "Платное хранение",
    COALESCE(cost_price.cost_price, 0::numeric) * COALESCE(sales."Продажа", 0::bigint)::numeric AS "Себестоимость сумма"
     FROM cte_sales sales
     LEFT JOIN cte_acceptance acceptance ON sales.nm_id = acceptance.nmid AND sales.date = acceptance.date
     LEFT JOIN cte_paid_storage storage ON sales.nm_id = storage.nm_id AND sales.date = storage.date
     LEFT JOIN cte_cost_price cost_price ON sales.nm_id = cost_price.nm_id
     left join adv_data ad on sales.nm_id = ad.nm_id::int and sales.date = ad.sale_dt::date