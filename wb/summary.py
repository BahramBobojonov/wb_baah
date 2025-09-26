import psycopg2
from psycopg2 import sql
import logging

# Set up logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Postgres configuration
PG_HOST = 'localhost'
PG_PORT = 5432
PG_USER = 'postgres'
PG_PASS = 'Dadajonim99'
PG_DB = 'postgres'
SCHEMA_NAME = 'wb'
SUMMARY_TABLE = 'report_summary'

# Parameters
VAT_RATE = 0.20  # 20% VAT
TAX_RATE = 0.06  # 6% tax
REALIZATIONREPORT_ID = 461238769

def connect_postgres():
    return psycopg2.connect(
        host=PG_HOST, port=PG_PORT, user=PG_USER, password=PG_PASS, dbname=PG_DB
    )

def create_summary_table(conn):
    with conn.cursor() as cur:
        # Ensure schema exists
        cur.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}" ).format(sql.Identifier(SCHEMA_NAME)))

        create_sql = sql.SQL("""
            CREATE TABLE IF NOT EXISTS {schema}.{table} (
                realizationreport_id INTEGER PRIMARY KEY,
                prodazha_do_komissii NUMERIC(18,4),
                vozvrat_do_komissii NUMERIC(18,4),
                prodazha_posle_komissii NUMERIC(18,4),
                vozvrat_posle_komissii NUMERIC(18,4),
                acquiring_fee_sum NUMERIC(18,4),
                korrektirovka_ekvayringa NUMERIC(18,4),
                kompensaciya_pri_vozvrate NUMERIC(18,4),
                kompensaciya_uscherba_prodazha NUMERIC(18,4),
                kompensaciya_uscherba_vozvrat NUMERIC(18,4),
                oplata_braka NUMERIC(18,4),
                chastichnaya_kompensaciya_braka NUMERIC(18,4),
                kompensaciya_braka NUMERIC(18,4),
                kompensaciya_podmenennogo_tovara NUMERIC(18,4),
                oplata_poteryannogo_tovara NUMERIC(18,4),
                kompensaciya_poteryannogo_tovara NUMERIC(18,4),
                oplata_po_itogam_inventarizacii NUMERIC(18,4),
                avansovaya_oplata_bez_dvizheniya_prodazha NUMERIC(18,4),
                avansovaya_oplata_bez_dvizheniya_vozvrat NUMERIC(18,4),
                komissia NUMERIC(18,4),
                margin_after_commission NUMERIC(18,4),
                k_perechisleniyu_za_tovar NUMERIC(18,4),
                logistics_total NUMERIC(18,4),
                logistics_count INTEGER,
                logistics_storno_count INTEGER,
                correction_count INTEGER,
                logistics_return_positive_total NUMERIC(18,4),
                logistics_return_positive_count INTEGER,
                bonus_return_total NUMERIC(18,4),
                bonus_return_count INTEGER,
                logistics_positive_total NUMERIC(18,4),
                penalties_total NUMERIC(18,4),
                additional_payment_total NUMERIC(18,4),
                storage_fee_total NUMERIC(18,4),
                storage_recalculation_total NUMERIC(18,4),
                storage_correction_total NUMERIC(18,4),
                acceptance_total NUMERIC(18,4),
                acceptance_recalculation_total NUMERIC(18,4),
                deduction_total NUMERIC(18,4),
                deduction_negative_total NUMERIC(18,4),
                deduction_positive_total NUMERIC(18,4),
                deduction_writeoff_total NUMERIC(18,4),
                deduction_adv_total NUMERIC(18,4),
                deduction_other_total NUMERIC(18,4),
                total_to_transfer NUMERIC(18,4),
                net_retail_amount NUMERIC(18,4),
                net_amount_after_vat NUMERIC(18,4),
                tax_to_pay NUMERIC(18,4),
                vat_amount NUMERIC(18,4),
                profit_after_all NUMERIC(18,4)
            )
        """).format(
            schema=sql.Identifier(SCHEMA_NAME),
            table=sql.Identifier(SUMMARY_TABLE)
        )
        cur.execute(create_sql)
        conn.commit()
        logger.info(f"Ensured summary table exists {SCHEMA_NAME}.{SUMMARY_TABLE}")

def execute_summary_query(conn):
    with conn.cursor() as cur:
        query = """
            SELECT 
                realizationreport_id,
                SUM(CASE WHEN doc_type_name = 'Продажа' THEN retail_price_withdisc_rub::numeric ELSE 0 END) AS prodazha_do_komissii,
                SUM(CASE WHEN doc_type_name = 'Возврат' THEN retail_price_withdisc_rub::numeric ELSE 0 END) AS vozvrat_do_komissii,
                SUM(CASE WHEN doc_type_name = 'Продажа' THEN ppvz_for_pay::numeric ELSE 0 END) AS prodazha_posle_komissii,
                SUM(CASE WHEN doc_type_name = 'Возврат' THEN ppvz_for_pay::numeric ELSE 0 END) AS vozvrat_posle_komissii,
                SUM(acquiring_fee::numeric) AS acquiring_fee_sum,
                SUM(CASE WHEN supplier_oper_name = 'Корректировка эквайринга' THEN ppvz_for_pay::numeric ELSE 0 END) AS korrektirovka_ekvayringa,
                SUM(CASE WHEN supplier_oper_name = 'Добровольная компенсация при возврате' THEN ppvz_for_pay::numeric ELSE 0 END) AS kompensaciya_pri_vozvrate,
                SUM(
                    CASE 
                        WHEN doc_type_name = 'Продажа' AND supplier_oper_name = 'Компенсация ущерба' THEN ppvz_for_pay::numeric 
                        ELSE 0 
                    END
                ) AS kompensaciya_uscherba_prodazha,
                SUM(
                    CASE 
                        WHEN doc_type_name = 'Возврат' AND supplier_oper_name = 'Компенсация ущерба' THEN ppvz_for_pay::numeric 
                        ELSE 0 
                    END
                ) AS kompensaciya_uscherba_vozvrat,
                SUM(CASE WHEN supplier_oper_name = 'Оплата брака' THEN ppvz_for_pay::numeric ELSE 0 END) AS oplata_braka,
                SUM(CASE WHEN supplier_oper_name = 'Частичная компенсация брака' THEN ppvz_for_pay::numeric ELSE 0 END) AS chastichnaya_kompensaciya_braka,
                SUM(CASE WHEN supplier_oper_name = 'Компенсация брака' THEN ppvz_for_pay::numeric ELSE 0 END) AS kompensaciya_braka,
                SUM(CASE WHEN supplier_oper_name = 'Компенсация подмененного товара' THEN ppvz_for_pay::numeric ELSE 0 END) AS kompensaciya_podmenennogo_tovara,
                SUM(CASE WHEN supplier_oper_name = 'Оплата потерянного товара' THEN ppvz_for_pay::numeric ELSE 0 END) AS oplata_poteryannogo_tovara,
                SUM(CASE WHEN supplier_oper_name = 'Компенсация потерянного товара' THEN ppvz_for_pay::numeric ELSE 0 END) AS kompensaciya_poteryannogo_tovara,
                SUM(CASE WHEN supplier_oper_name = 'Оплата по итогам инвентаризации' THEN ppvz_for_pay::numeric ELSE 0 END) AS oplata_po_itogam_inventarizacii,
                SUM(
                    CASE 
                        WHEN doc_type_name = 'Продажа' AND supplier_oper_name = 'Авансовая оплата за товар без движения' THEN ppvz_for_pay::numeric 
                        ELSE 0 
                    END
                ) AS avansovaya_oplata_bez_dvizheniya_prodazha,
                SUM(
                    CASE 
                        WHEN doc_type_name = 'Возврат' AND supplier_oper_name = 'Авансовая оплата за товар без движения' THEN ppvz_for_pay::numeric 
                        ELSE 0 
                    END
                ) AS avansovaya_oplata_bez_dvizheniya_vozvrat,
                (SUM(CASE WHEN doc_type_name = 'Продажа' THEN retail_price_withdisc_rub::numeric ELSE 0 END) - 
                 SUM(CASE WHEN doc_type_name = 'Возврат' THEN retail_price_withdisc_rub::numeric ELSE 0 END)) - 
                (SUM(CASE WHEN doc_type_name = 'Продажа' THEN ppvz_for_pay::numeric ELSE 0 END) -
                 SUM(CASE WHEN doc_type_name = 'Возврат' THEN ppvz_for_pay::numeric ELSE 0 END)) AS komissia,
                (
                  (
                    SUM(CASE WHEN doc_type_name = 'Продажа' THEN retail_price_withdisc_rub::numeric ELSE 0 END)
                    - SUM(CASE WHEN doc_type_name = 'Возврат' THEN retail_price_withdisc_rub::numeric ELSE 0 END)
                    - (
                        SUM(CASE WHEN doc_type_name = 'Продажа' THEN ppvz_for_pay::numeric ELSE 0 END)
                        - SUM(CASE WHEN doc_type_name = 'Возврат' THEN ppvz_for_pay::numeric ELSE 0 END)
                      )
                  )
                  /
                  NULLIF(
                    SUM(CASE WHEN doc_type_name = 'Продажа' THEN retail_price_withdisc_rub::numeric ELSE 0 END)
                    - SUM(CASE WHEN doc_type_name = 'Возврат' THEN retail_price_withdisc_rub::numeric ELSE 0 END), 0
                  )
                ) AS margin_after_commission,
                (
                    SUM(CASE WHEN doc_type_name = 'Продажа' THEN ppvz_for_pay::numeric ELSE 0 END) -
                    SUM(CASE WHEN doc_type_name = 'Возврат' THEN ppvz_for_pay::numeric ELSE 0 END)) AS k_perechisleniyu_za_tovar,
                SUM(
                    CASE 
                        WHEN supplier_oper_name = 'Логистика' THEN delivery_rub::numeric
                        WHEN supplier_oper_name = 'Логистика сторно' THEN -delivery_rub::numeric
                        WHEN supplier_oper_name = 'Коррекция логистики' THEN delivery_rub::numeric
                        ELSE 0
                    END
                ) AS logistics_total,
                COUNT(CASE WHEN supplier_oper_name = 'Логистика' THEN 1 END) AS logistics_count,
                COUNT(CASE WHEN supplier_oper_name = 'Логистика сторно' THEN 1 END) AS logistics_storno_count,
                COUNT(CASE WHEN supplier_oper_name = 'Коррекция логистики' THEN 1 END) AS correction_count,
                SUM(CASE WHEN supplier_oper_name = 'Логистика' AND return_amount::numeric > 0 THEN delivery_rub::numeric ELSE 0 END) AS logistics_return_positive_total,
                COUNT(CASE WHEN supplier_oper_name = 'Логистика' AND return_amount::numeric > 0 THEN 1 END) AS logistics_return_positive_count,
                SUM(CASE WHEN doc_type_name = 'Логистика' AND bonus_type_name = 'Возврат брака (К продавцу)' THEN delivery_rub::numeric ELSE 0 END) AS bonus_return_total,
                COUNT(CASE WHEN doc_type_name = 'Логистика' AND bonus_type_name = 'Возврат брака (К продавцу)' THEN 1 END) AS bonus_return_count,
                SUM(CASE WHEN supplier_oper_name = 'Логистика' AND delivery_amount::numeric > 0 THEN delivery_rub::numeric ELSE 0 END) AS logistics_positive_total,
                SUM(CASE WHEN supplier_oper_name IN ('Штраф', 'Штрафы и доплаты') THEN penalty::numeric ELSE 0 END) AS penalties_total,
                SUM(CASE WHEN supplier_oper_name = 'Доплаты' THEN additional_payment::numeric ELSE 0 END) AS additional_payment_total,
                SUM(storage_fee::numeric) AS storage_fee_total,
                SUM(CASE WHEN supplier_oper_name = 'Пересчет хранения' THEN storage_fee::numeric ELSE 0 END) AS storage_recalculation_total,
                SUM(CASE WHEN supplier_oper_name = 'Корректировка хранения' THEN storage_fee::numeric ELSE 0 END) AS storage_correction_total,
                SUM(acceptance::numeric) AS acceptance_total,
                SUM(CASE WHEN supplier_oper_name = 'Пересчет платной приемки' THEN acceptance::numeric ELSE 0 END) AS acceptance_recalculation_total,
                SUM(deduction::numeric) AS deduction_total,
                SUM(CASE WHEN deduction::numeric < 0 THEN deduction::numeric ELSE 0 END) AS deduction_negative_total,
                SUM(CASE WHEN deduction::numeric > 0 THEN deduction::numeric ELSE 0 END) AS deduction_positive_total,
                SUM(CASE WHEN bonus_type_name LIKE 'Списание за отзыв%%' THEN deduction::numeric ELSE 0 END) AS deduction_writeoff_total,
                SUM(CASE WHEN bonus_type_name LIKE '%%Продвижение%%' THEN deduction::numeric ELSE 0 END) AS deduction_adv_total,
                SUM(CASE WHEN bonus_type_name NOT LIKE '%%Продвижение%%' AND bonus_type_name NOT LIKE 'Списание за отзыв%%' THEN deduction::numeric ELSE 0 END) AS deduction_other_total,
                (
                    SUM(CASE WHEN doc_type_name = 'Продажа' THEN ppvz_for_pay::numeric ELSE 0 END) -
                    SUM(CASE WHEN doc_type_name = 'Возврат' THEN ppvz_for_pay::numeric ELSE 0 END)
                )
                - SUM(CASE WHEN supplier_oper_name = 'Логистика' THEN delivery_rub::numeric WHEN supplier_oper_name = 'Логистика сторно' THEN -delivery_rub::numeric WHEN supplier_oper_name = 'Коррекция логистики' THEN delivery_rub::numeric ELSE 0 END)
                - SUM(CASE WHEN supplier_oper_name IN ('Штраф', 'Штрафы и доплаты') THEN penalty::numeric ELSE 0 END)
                - SUM(CASE WHEN supplier_oper_name = 'Доплаты' THEN additional_payment::numeric ELSE 0 END)
                - SUM(storage_fee::numeric)
                - SUM(acceptance::numeric)
                - SUM(deduction::numeric)
                AS total_to_transfer,
                SUM(CASE WHEN doc_type_name = 'Продажа' THEN retail_amount::numeric ELSE 0 END)
                - SUM(CASE WHEN doc_type_name = 'Возврат' THEN retail_amount::numeric ELSE 0 END) AS net_retail_amount,
                (
                    SUM(CASE WHEN doc_type_name = 'Продажа' THEN retail_amount::numeric ELSE 0 END)
                    - SUM(CASE WHEN doc_type_name = 'Возврат' THEN retail_amount::numeric ELSE 0 END)
                )
                - (
                    (
                        SUM(CASE WHEN doc_type_name = 'Продажа' THEN retail_amount::numeric ELSE 0 END)
                        - SUM(CASE WHEN doc_type_name = 'Возврат' THEN retail_amount::numeric ELSE 0 END)
                    ) * %(vat_rate)s / (1 + %(vat_rate)s)
                ) AS net_amount_after_vat,
                (
                    (
                        SUM(CASE WHEN doc_type_name = 'Продажа' THEN retail_amount::numeric ELSE 0 END)
                        - SUM(CASE WHEN doc_type_name = 'Возврат' THEN retail_amount::numeric ELSE 0 END)
                    )
                    - (
                        (
                            SUM(CASE WHEN doc_type_name = 'Продажа' THEN retail_amount::numeric ELSE 0 END)
                            - SUM(CASE WHEN doc_type_name = 'Возврат' THEN retail_amount::numeric ELSE 0 END)
                        ) * %(vat_rate)s / (1 + %(vat_rate)s)
                    )
                ) * %(tax_rate)s AS tax_to_pay,
                (
                    SUM(CASE WHEN doc_type_name = 'Продажа' THEN retail_amount::numeric ELSE 0 END)
                    - SUM(CASE WHEN doc_type_name = 'Возврат' THEN retail_amount::numeric ELSE 0 END)
                ) * %(vat_rate)s / (1 + %(vat_rate)s) AS vat_amount,
                CASE 
                WHEN 
                    (SUM(CASE WHEN doc_type_name = 'Продажа' THEN retail_price_withdisc_rub::numeric ELSE 0 END)
                    - SUM(CASE WHEN doc_type_name = 'Возврат' THEN retail_price_withdisc_rub::numeric ELSE 0 END)) > 0
                THEN
                    (
                        (
                            SUM(CASE WHEN doc_type_name = 'Продажа' THEN ppvz_for_pay::numeric ELSE 0 END)
                            - SUM(CASE WHEN doc_type_name = 'Возврат' THEN ppvz_for_pay::numeric ELSE 0 END)
                        )
                        - SUM(CASE WHEN supplier_oper_name = 'Логистика' THEN delivery_rub::numeric WHEN supplier_oper_name = 'Логистика сторно' THEN -delivery_rub::numeric WHEN supplier_oper_name = 'Коррекция логистики' THEN delivery_rub::numeric ELSE 0 END)
                        - SUM(CASE WHEN supplier_oper_name IN ('Штраф', 'Штрафы и доплаты') THEN penalty::numeric ELSE 0 END)
                        - SUM(CASE WHEN supplier_oper_name = 'Доплаты' THEN additional_payment::numeric ELSE 0 END)
                        - SUM(storage_fee::numeric)
                        - SUM(acceptance::numeric)
                        - SUM(deduction::numeric)
                    )
                    - (
                        (
                            SUM(CASE WHEN doc_type_name = 'Продажа' THEN retail_amount::numeric ELSE 0 END)
                            - SUM(CASE WHEN doc_type_name = 'Возврат' THEN retail_amount::numeric ELSE 0 END)
                        )
                        - (
                            (
                                SUM(CASE WHEN doc_type_name = 'Продажа' THEN retail_amount::numeric ELSE 0 END)
                                - SUM(CASE WHEN doc_type_name = 'Возврат' THEN retail_amount::numeric ELSE 0 END)
                            ) * %(vat_rate)s / (1 + %(vat_rate)s)
                        )
                    ) * %(tax_rate)s
                    - (
                        SUM(CASE WHEN doc_type_name = 'Продажа' THEN retail_amount::numeric ELSE 0 END)
                        - SUM(CASE WHEN doc_type_name = 'Возврат' THEN retail_amount::numeric ELSE 0 END)
                    ) * %(vat_rate)s / (1 + %(vat_rate)s)
                ELSE 0
                END AS profit_after_all
            FROM wb.report_detail_by_period
            WHERE realizationreport_id = %(report_id)s
            GROUP BY realizationreport_id
        """

        params = {"vat_rate": VAT_RATE, "tax_rate": TAX_RATE, "report_id": REALIZATIONREPORT_ID}
        cur.execute(query, params)
        row = cur.fetchone()

        if not row:
            logger.warning("Нет данных для указанного realizationreport_id")
            return

        colnames = [desc.name for desc in cur.description]
        insert_columns = sql.SQL(', ').join(sql.Identifier(c) for c in colnames)
        placeholders = sql.SQL(', ').join(sql.Placeholder() for _ in colnames)
        update_sets = sql.SQL(', ').join(
            sql.SQL("{col} = EXCLUDED.{col}").format(col=sql.Identifier(c)) for c in colnames if c != 'realizationreport_id'
        )

        insert_sql = sql.SQL("""
            INSERT INTO {schema}.{table} ({cols})
            VALUES ({vals})
            ON CONFLICT (realizationreport_id) DO UPDATE SET {updates}
        """).format(
            schema=sql.Identifier(SCHEMA_NAME),
            table=sql.Identifier(SUMMARY_TABLE),
            cols=insert_columns,
            vals=placeholders,
            updates=update_sets
        )

        cur.execute(insert_sql, row)
        conn.commit()
        logger.info("Сводные данные обновлены/добавлены для report_id=%s", REALIZATIONREPORT_ID)

def main():
    conn = connect_postgres()
    try:
        create_summary_table(conn)
        execute_summary_query(conn)
    finally:
        conn.close()

if __name__ == '__main__':
    main()
