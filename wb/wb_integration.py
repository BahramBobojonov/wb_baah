import os
import sys
from datetime import datetime, timedelta
import gspread
from google.oauth2.service_account import Credentials
import requests
import psycopg2
from psycopg2 import sql
from psycopg2.extras import execute_values
from dateutil.relativedelta import relativedelta
import json
import logging

# Set up logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Google Sheets configuration
SPREADSHEET_ID = '15thyGyoR3qUud50Z1L7nwaN6aNob6rqwF4qA4w1UfnQ'
SHEET_NAME = 'Инвесторы'
CRED_FILE = 'cred.json'

# Postgres configuration
PG_HOST = 'localhost'
PG_PORT = 5432
PG_USER = 'postgres'
PG_PASS = 'Dadajonim99'
PG_DB = 'postgres'  # Default DB, change if needed
SCHEMA_NAME = 'wb'
TABLE_NAME = 'report_detail_by_period'

# WB API base URL
WB_API_URL = 'https://statistics-api.wildberries.ru/api/v5/supplier/reportDetailByPeriod'

def authenticate_google_sheets():
    """Authenticate with Google Sheets using service account."""
    try:
        scope = ['https://www.googleapis.com/auth/spreadsheets']
        creds = Credentials.from_service_account_file(CRED_FILE, scopes=scope)
        client = gspread.authorize(creds)
        logger.info("Google Sheets authentication successful.")
        return client
    except Exception as e:
        logger.error(f"Google Sheets authentication failed: {e}")
        raise

def read_investors_data(client):
    """Read investors data from Google Sheets."""
    try:
        sheet = client.open_by_key(SPREADSHEET_ID).worksheet(SHEET_NAME)
        all_values = sheet.get_all_values()
        if not all_values:
            return []
        # Skip header row (index 0)
        investors = []
        for row in all_values[1:]:
            if len(row) < 5:
                continue
            legal_name = str(row[2]).strip() if row[2] else ''  # Column C (0-based index 2)
            api_key = str(row[4]).strip() if row[4] else ''     # Column E (0-based index 4)
            if api_key and legal_name:
                investors.append({'legal_name': legal_name, 'api_key': api_key})
        logger.info(f"Read {len(investors)} valid investors from sheet.")
        return investors
    except Exception as e:
        logger.error(f"Failed to read Google Sheets: {e}")
        raise

def get_last_month_dates():
    """Calculate date range for the last calendar month."""
    today = datetime.now()
    # First day of last month
    first_day = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    # Last day of last month
    last_day = first_day + relativedelta(months=1) - timedelta(days=1)
    date_from = first_day.strftime('%Y-%m-%d') + 'T00:00:00'
    date_to = last_day.strftime('%Y-%m-%d') + 'T23:59:59'
    logger.info(f"Last month period: {date_from} to {date_to}")
    return date_from, date_to

def fetch_wb_data(api_key, date_from, date_to):
    """Fetch data from WB API for a given key, handling pagination."""
    all_data = []
    rrdid = 0
    while True:
        params = {
            'dateFrom': date_from,
            'dateTo': date_to,
            'limit': 100000,
            'rrdid': rrdid
        }
        headers = {'Authorization': api_key}
        try:
            response = requests.get(WB_API_URL, params=params, headers=headers, timeout=30)
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, list):
                logger.warning(f"Unexpected response format for key {api_key[:10]}...: {data}")
                break
            if not data:
                logger.info(f"Pagination complete for key {api_key[:10]}... (empty response)")
                break
            all_data.extend(data)
            # Get last rrd_id for next page
            last_record = data[-1]
            rrdid = last_record.get('rrd_id', 0)
            if rrdid == 0:
                break  # No more data
            logger.info(f"Fetched {len(data)} records (page rrdid={rrdid - len(data)}), total so far: {len(all_data)} for key {api_key[:10]}...")
        except requests.exceptions.RequestException as e:
            logger.error(f"API request failed for key {api_key[:10]}... (rrdid={rrdid}): {e}")
            break
        except json.JSONDecodeError as e:
            logger.error(f"JSON decode error for key {api_key[:10]}... (rrdid={rrdid}): {e}")
            break
    logger.info(f"Total fetched {len(all_data)} records for key {api_key[:10]}...")
    return all_data

def infer_schema(sample_data):
    """Infer SQL schema from sample JSON data."""
    if not sample_data:
        raise ValueError("No sample data to infer schema.")
    
    sample_record = sample_data[0]
    columns = []
    for key, value in sample_record.items():
        if key == 'legal_name':  # Added field
            col_type = 'TEXT'
        elif isinstance(value, str):
            if '-' in value and len(value) == 10 and value[4] == '-' and value[7] == '-':  # YYYY-MM-DD date
                col_type = 'DATE'
            elif 'T' in value and ':' in value:  # ISO datetime like YYYY-MM-DDTHH:MM:SS
                col_type = 'TIMESTAMP'
            else:
                col_type = 'TEXT'
        elif isinstance(value, int):
            col_type = 'NUMERIC(18,4)'
        elif isinstance(value, float):
            col_type = 'NUMERIC(18,4)'
        elif isinstance(value, bool):
            col_type = 'NUMERIC(18,4)'
        else:
            col_type = 'TEXT'
        columns.append((key, col_type))
    
    # Add legal_name if not present
    if 'legal_name' not in [col[0] for col in columns]:
        columns.insert(0, ('legal_name', 'TEXT'))
    
    logger.info(f"Inferred schema with {len(columns)} columns.")
    return columns

def create_schema_and_table(conn, columns):
    """Create schema and table if not exists."""
    with conn.cursor() as cur:
        # Create schema
        cur.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(SCHEMA_NAME)))
        
        # Create table
        col_defs = [sql.SQL("{} {}").format(sql.Identifier(col[0]), sql.SQL(col[1])) for col in columns]
        create_table_sql = sql.SQL("""
            DROP TABLE IF EXISTS {schema}.{table};
            CREATE TABLE {schema}.{table} (
                {cols},
                CONSTRAINT unique_record UNIQUE (legal_name, rrd_id)
            )
        """).format(
            schema=sql.Identifier(SCHEMA_NAME),
            table=sql.Identifier(TABLE_NAME),
            cols=sql.SQL(', ').join(col_defs)
        )
        cur.execute(create_table_sql)
        conn.commit()
        logger.info(f"Created/verified table {SCHEMA_NAME}.{TABLE_NAME}")

def upsert_data(conn, all_records):
    """Upsert all records into Postgres."""
    if not all_records:
        logger.info("No records to upsert.")
        return
    
    with conn.cursor() as cur:
        # Get columns excluding legal_name for update (but include all for insert)
        columns = [col[0] for col in infer_schema([all_records[0]['record']])]  # Reuse inference
        insert_cols = sql.SQL(', ').join(sql.Identifier(c) for c in columns)
        placeholders = sql.SQL(', ').join(sql.Placeholder() for _ in columns)
        update_sets = sql.SQL(', ').join(
            sql.SQL("{} = EXCLUDED.{}").format(sql.Identifier(c), sql.Identifier(c)) for c in columns if c not in ['legal_name', 'rrd_id']
        )  # Update all except keys
        
        upsert_sql = sql.SQL("""
            INSERT INTO {schema}.{table} ({insert_cols})
            VALUES ({placeholders})
            ON CONFLICT (legal_name, rrd_id)
            DO UPDATE SET {update_sets}
        """).format(
            schema=sql.Identifier(SCHEMA_NAME),
            table=sql.Identifier(TABLE_NAME),
            insert_cols=insert_cols,
            placeholders=placeholders,
            update_sets=update_sets
        )
        
        # Prepare data and execute upsert one by one (for complex ON CONFLICT)
        data = []
        def normalize_value(val):
            if val is None:
                return None
            if isinstance(val, bool):
                return 1 if val else 0
            if isinstance(val, (int, float)):
                return val
            if isinstance(val, str):
                return val
            return str(val)

        for record in all_records:
            row_dict = {**record['record'], 'legal_name': record['legal_name']}
            data.append(tuple(normalize_value(row_dict.get(col, None)) for col in columns))
        
        for row in data:
            cur.execute(upsert_sql, row)
        conn.commit()
        logger.info(f"Upserted {len(data)} records.")

def main():
    # Authenticate Google Sheets
    client = authenticate_google_sheets()
    
    # Read investors
    investors = read_investors_data(client)
    if not investors:
        logger.error("No investors data found.")
        return
    
    # Get date range
    date_from, date_to = get_last_month_dates()
    
    # Fetch data for each investor
    all_records = []
    sample_data = None
    for investor in investors:
        legal_name = investor['legal_name']
        api_key = investor['api_key']
        data = fetch_wb_data(api_key, date_from, date_to)
        if data and not sample_data:
            sample_data = data  # First non-empty for schema
        for record in data:
            all_records.append({'legal_name': legal_name, 'record': record})
        if not data:
            logger.warning(f"No data for investor: {legal_name}")
    
    if not all_records:
        logger.error("No data fetched from any API.")
        return
    
    # Connect to Postgres
    try:
        conn = psycopg2.connect(
            host=PG_HOST, port=PG_PORT, user=PG_USER, password=PG_PASS, dbname=PG_DB
        )
        logger.info("Postgres connection successful.")
    except Exception as e:
        logger.error(f"Postgres connection failed: {e}")
        return
    
    try:
        # Infer schema and create table
        if sample_data:
            columns = infer_schema(sample_data)
            create_schema_and_table(conn, columns)
        
        # Upsert data
        upsert_data(conn, all_records)
        
    finally:
        conn.close()
        logger.info("Postgres connection closed.")

if __name__ == '__main__':
    main()