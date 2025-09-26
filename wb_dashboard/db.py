from sqlalchemy import Column, Integer, String, DateTime, JSON, Float, Date, func
from sqlalchemy.dialects.postgresql import JSONB as PGJSONB
from sqlalchemy import create_engine, MetaData, Table, Column, String, DateTime
from decimal import Decimal
from config import Base, engine, SessionLocal, logger
from datetime import datetime
import json

class WBAnalytics(Base):
    __tablename__ = 'wb_analytics'

    id = Column(Integer, primary_key=True, index=True)
    date_from = Column(Date, nullable=False)
    date_to = Column(Date, nullable=False)
    prodazha_do_komissii = Column(Float, default=0.0)
    vozvrat_do_komissii = Column(Float, default=0.0)
    prodazha_posle_komissii = Column(Float, default=0.0)
    vozvrat_posle_komissii = Column(Float, default=0.0)
    acquiring_fee_sum = Column(Float, default=0.0)
    korrektirovka_ekvayringa = Column(Float, default=0.0)
    kompensaciya_pri_vozvrate = Column(Float, default=0.0)
    kompensaciya_uscherba_prodazha = Column(Float, default=0.0)
    kompensaciya_uscherba_vozvrat = Column(Float, default=0.0)
    oplata_braka = Column(Float, default=0.0)
    chastichnaya_kompensaciya_braka = Column(Float, default=0.0)
    kompensaciya_braka = Column(Float, default=0.0)
    kompensaciya_podmenennogo_tovara = Column(Float, default=0.0)
    oplata_poteryannogo_tovara = Column(Float, default=0.0)
    kompensaciya_poteryannogo_tovara = Column(Float, default=0.0)
    oplata_po_itogam_inventarizacii = Column(Float, default=0.0)
    avansovaya_oplata_bez_dvizheniya_prodazha = Column(Float, default=0.0)
    avansovaya_oplata_bez_dvizheniya_vozvrat = Column(Float, default=0.0)
    komossia = Column(Float, default=0.0)
    margin_after_commission = Column(Float, default=0.0)
    created_at = Column(DateTime, default=func.now())

# Create wb_analytics table
Base.metadata.create_all(bind=engine)

def get_db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def create_raw_table(method_name: str):
    """Dynamically create raw table for API method if not exists."""
    table_name = f"wb_raw_{method_name.replace('/', '_').replace('-', '_')}"
    metadata = MetaData(bind=engine)
    
    if not engine.dialect.has_table(engine, table_name):
        raw_table = Table(
            table_name,
            metadata,
            Column('id', Integer, primary_key=True),
            Column('timestamp', DateTime, default=func.now()),
            Column('method', String(255), nullable=False),
            Column('date_from', Date, nullable=False),
            Column('date_to', Date, nullable=False),
            Column('data', JSONB, nullable=False),
            # Assume unique on date_from, date_to, and a data_id if present
            # For upsert, we'll use ON CONFLICT on (date_from, date_to, data['id']::text) but dynamic
        )
        metadata.create_all(engine)
        logger.info(f"Created raw table: {table_name}")
    else:
        logger.info(f"Raw table {table_name} already exists")

def upsert_raw_data(method: str, data_list: list, date_from: str, date_to: str):
    """Upsert API data to raw table. Assumes data_list is list of dicts."""
    create_raw_table(method)
    table_name = f"wb_raw_{method.replace('/', '_').replace('-', '_')}"
    metadata = MetaData(bind=engine)
    raw_table = Table(table_name, metadata, autoload_with=engine)
    
    with engine.begin() as conn:
        for item in data_list:
            # Use hash for unique if no id, but better to add unique constraint later
            stmt = raw_table.insert().values(
                method=method,
                date_from=date_from,
                date_to=date_to,
                data=item
            ).on_conflict_do_update(
                index_elements=['date_from', 'date_to', 'method'],
                set_={
                    'timestamp': func.now(),
                    'data': item
                }
            )
            conn.execute(stmt)
    logger.info(f"Upserted {len(data_list)} records to {table_name}")

def aggregate_to_analytics(raw_table_name: str, date_from: str, date_to: str):
    """Execute SQL aggregation on raw table (JSONB) and upsert to wb_analytics."""
    sql = f"""
    INSERT INTO wb_analytics (
        date_from, date_to,
        prodazha_do_komissii, vozvrat_do_komissii, prodazha_posle_komissii, vozvrat_posle_komissii,
        acquiring_fee_sum, korrektirovka_ekvayringa, kompensaciya_pri_vozvrate,
        kompensaciya_uscherba_prodazha, kompensaciya_uscherba_vozvrat, oplata_braka,
        chastichnaya_kompensaciya_braka, kompensaciya_braka, kompensaciya_podmenennogo_tovara,
        oplata_poteryannogo_tovara, kompensaciya_poteryannogo_tovara, oplata_po_itogam_inventarizacii,
        avansovaya_oplata_bez_dvizheniya_prodazha, avansovaya_oplata_bez_dvizheniya_vozvrat,
        komossia, margin_after_commission
    )
    SELECT
        '{date_from}'::date as date_from,
        '{date_to}'::date as date_to,
        SUM(CASE WHEN (data->>'doc_type_name') = 'Продажа' THEN (data->>'retail_price_withdisc_rub')::numeric ELSE 0 END) AS prodazha_do_komissii,
        SUM(CASE WHEN (data->>'doc_type_name') = 'Возврат' THEN (data->>'retail_price_withdisc_rub')::numeric ELSE 0 END) AS vozvrat_do_komissii,
        SUM(CASE WHEN (data->>'doc_type_name') = 'Продажа' THEN (data->>'ppvz_for_pay')::numeric ELSE 0 END) AS prodazha_posle_komissii,
        SUM(CASE WHEN (data->>'doc_type_name') = 'Возврат' THEN (data->>'ppvz_for_pay')::numeric ELSE 0 END) AS vozvrat_posle_komissii,
        SUM((data->>'acquiring_fee')::numeric) AS acquiring_fee_sum,
        SUM(CASE WHEN (data->>'supplier_oper_name') = 'Корректировка эквайринга' THEN (data->>'ppvz_for_pay')::numeric ELSE 0 END) AS korrektirovka_ekvayringa,
        SUM(CASE WHEN (data->>'supplier_oper_name') = 'Добровольная компенсация при возврате' THEN (data->>'ppvz_for_pay')::numeric ELSE 0 END) AS kompensaciya_pri_vozvrate,
        SUM(CASE WHEN (data->>'doc_type_name') = 'Продажа' AND (data->>'supplier_oper_name') = 'Компенсация ущерба' THEN (data->>'ppvz_for_pay')::numeric ELSE 0 END) AS kompensaciya_uscherba_prodazha,
        SUM(CASE WHEN (data->>'doc_type_name') = 'Возврат' AND (data->>'supplier_oper_name') = 'Компенсация ущерба' THEN (data->>'ppvz_for_pay')::numeric ELSE 0 END) AS kompensaciya_uscherba_vozvrat,
        SUM(CASE WHEN (data->>'supplier_oper_name') = 'Оплата брака' THEN (data->>'ppvz_for_pay')::numeric ELSE 0 END) AS oplata_braka,
        SUM(CASE WHEN (data->>'supplier_oper_name') = 'Частичная компенсация брака' THEN (data->>'ppvz_for_pay')::numeric ELSE 0 END) AS chastichnaya_kompensaciya_braka,
        SUM(CASE WHEN (data->>'supplier_oper_name') = 'Компенсация брака' THEN (data->>'ppvz_for_pay')::numeric ELSE 0 END) AS kompensaciya_braka,
        SUM(CASE WHEN (data->>'supplier_oper_name') = 'Компенсация подмененного товара' THEN (data->>'ppvz_for_pay')::numeric ELSE 0 END) AS kompensaciya_podmenennogo_tovara,
        SUM(CASE WHEN (data->>'supplier_oper_name') = 'Оплата потерянного товара' THEN (data->>'ppvz_for_pay')::numeric ELSE 0 END) AS oplata_poteryannogo_tovara,
        SUM(CASE WHEN (data->>'supplier_oper_name') = 'Компенсация потерянного товара' THEN (data->>'ppvz_for_pay')::numeric ELSE 0 END) AS kompensaciya_poteryannogo_tovara,
        SUM(CASE WHEN (data->>'supplier_oper_name') = 'Оплата по итогам инвентаризации' THEN (data->>'ppvz_for_pay')::numeric ELSE 0 END) AS oplata_po_itogam_inventarizacii,
        SUM(CASE WHEN (data->>'doc_type_name') = 'Продажа' AND (data->>'supplier_oper_name') = 'Авансовая оплата за товар без движения' THEN (data->>'ppvz_for_pay')::numeric ELSE 0 END) AS avansovaya_oplata_bez_dvizheniya_prodazha,
        SUM(CASE WHEN (data->>'doc_type_name') = 'Возврат' AND (data->>'supplier_oper_name') = 'Авансовая оплата за товар без движения' THEN (data->>'ppvz_for_pay')::numeric ELSE 0 END) AS avansovaya_oplata_bez_dvizheniya_vozvrat,
        (SUM(CASE WHEN (data->>'doc_type_name') = 'Продажа' THEN (data->>'retail_price_withdisc_rub')::numeric ELSE 0 END) -
         SUM(CASE WHEN (data->>'doc_type_name') = 'Возврат' THEN (data->>'retail_price_withdisc_rub')::numeric ELSE 0 END)) -
        (SUM(CASE WHEN (data->>'doc_type_name') = 'Продажа' THEN (data->>'ppvz_for_pay')::numeric ELSE 0 END) -
         SUM(CASE WHEN (data->>'doc_type_name') = 'Возврат' THEN (data->>'ppvz_for_pay')::numeric ELSE 0 END)) AS komossia,
        (
          (SUM(CASE WHEN (data->>'doc_type_name') = 'Продажа' THEN (data->>'retail_price_withdisc_rub')::numeric ELSE 0 END) -
           SUM(CASE WHEN (data->>'doc_type_name') = 'Возврат' THEN (data->>'retail_price_withdisc_rub')::numeric ELSE 0 END) -
           (SUM(CASE WHEN (data->>'doc_type_name') = 'Продажа' THEN (data->>'ppvz_for_pay')::numeric ELSE 0 END) -
            SUM(CASE WHEN (data->>'doc_type_name') = 'Возврат' THEN (data->>'ppvz_for_pay')::numeric ELSE 0 END))
          ) /
          NULLIF((SUM(CASE WHEN (data->>'doc_type_name') = 'Продажа' THEN (data->>'retail_price_withdisc_rub')::numeric ELSE 0 END) -
                  SUM(CASE WHEN (data->>'doc_type_name') = 'Возврат' THEN (data->>'retail_price_withdisc_rub')::numeric ELSE 0 END)),0)
        ) AS margin_after_commission
    FROM public.{raw_table_name}
    WHERE date_from = '{date_from}'::date AND date_to = '{date_to}'::date
    ON CONFLICT (date_from, date_to) DO UPDATE SET
        prodazha_do_komissii = EXCLUDED.prodazha_do_komissii,
        vozvrat_do_komissii = EXCLUDED.vozvrat_do_komissii,
        prodazha_posle_komissii = EXCLUDED.prodazha_posle_komissii,
        vozvrat_posle_komissii = EXCLUDED.vozvrat_posle_komissii,
        acquiring_fee_sum = EXCLUDED.acquiring_fee_sum,
        korrektirovka_ekvayringa = EXCLUDED.korrektirovka_ekvayringa,
        kompensaciya_pri_vozvrate = EXCLUDED.kompensaciya_pri_vozvrate,
        kompensaciya_uscherba_prodazha = EXCLUDED.kompensaciya_uscherba_prodazha,
        kompensaciya_uscherba_vozvrat = EXCLUDED.kompensaciya_uscherba_vozvrat,
        oplata_braka = EXCLUDED.oplata_braka,
        chastichnaya_kompensaciya_braka = EXCLUDED.chastichnaya_kompensaciya_braka,
        kompensaciya_braka = EXCLUDED.kompensaciya_braka,
        kompensaciya_podmenennogo_tovara = EXCLUDED.kompensaciya_podmenennogo_tovara,
        oplata_poteryannogo_tovara = EXCLUDED.oplata_poteryannogo_tovara,
        kompensaciya_poteryannogo_tovara = EXCLUDED.kompensaciya_poteryannogo_tovara,
        oplata_po_itogam_inventarizacii = EXCLUDED.oplata_po_itogam_inventarizacii,
        avansovaya_oplata_bez_dvizheniya_prodazha = EXCLUDED.avansovaya_oplata_bez_dvizheniya_prodazha,
        avansovaya_oplata_bez_dvizheniya_vozvrat = EXCLUDED.avansovaya_oplata_bez_dvizheniya_vozvrat,
        komossia = EXCLUDED.komossia,
        margin_after_commission = EXCLUDED.margin_after_commission;
    """
    with engine.begin() as conn:
        try:
            result = conn.execute(sql)
            logger.info(f"Aggregated data for {date_from} to {date_to} from {raw_table_name}")
        except Exception as e:
            logger.error(f"Aggregation failed: {e}")