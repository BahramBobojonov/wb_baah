#!/usr/bin/env python3

import requests
import pandas as pd
from sqlalchemy import text, create_engine
from datetime import datetime, timedelta
import time
import gspread
import os

# For local testing; switch to remote for prod server: 'postgresql://bahram:Dadajonim99@94.103.84.245:5432/wb_baah'
engine = create_engine('postgresql://bahram:Dadajonim99@94.103.84.245:5432/wb_baah')

# Google Sheets setup - relative path for server compatibility
cred_path = os.path.join(os.path.dirname(__file__), 'cred.json')
gc = gspread.service_account(filename=cred_path)
worksheet = gc.open_by_key("15thyGyoR3qUud50Z1L7nwaN6aNob6rqwF4qA4w1UfnQ").sheet1
df_investors = pd.DataFrame(worksheet.get_all_records())
df_investors = df_investors[(df_investors['API ключ'] != '') & (df_investors['API ключ'] != None)]

dict_api = dict(zip(df_investors['API ключ'], df_investors['Имя Юрлица']))

# Configurable dates - for testing, use small period; for full, '2024-01-29'
start_date = (datetime.now() - timedelta(days=14)).strftime('%Y-%m-%d')  # Last 14 days as requested
end_date = datetime.today().strftime('%Y-%m-%d')

def fetch_report_chunk(api_key, date_from, date_to, rrdid):
    """
    Fetch a single chunk of the report.
    """
    url = "https://statistics-api.wildberries.ru/api/v5/supplier/reportDetailByPeriod"
    headers = {
        'Authorization': api_key,
        'Content-Type': 'application/json'
    }
    params = {
        'dateFrom': date_from,
        'dateTo': date_to,
        'rrdid': rrdid,
        'limit': 100000
    }
    response = requests.get(url, headers=headers, params=params)
    if response.status_code != 200:
        print(f"API request failed for key {api_key[:10]}... with status {response.status_code}: {response.text[:200]}. Skipping supplier.")
        return None, 0
    data = response.json()
    if not data:
        return pd.DataFrame(), 0
    df = pd.DataFrame(data)
    df.columns = df.columns.str.lower()  # Normalize to lowercase
    next_rrdid = data[-1].get('rrd_id', 0) if len(data) == 100000 else 0
    return df, next_rrdid

def schema_exists(engine, schema):
    """
    Check if schema exists.
    """
    query = text(f"""
        SELECT EXISTS (
            SELECT FROM information_schema.schemata 
            WHERE schema_name = '{schema}'
        );
    """)
    try:
        result = pd.read_sql(query, engine).iloc[0, 0]
        return bool(result)
    except Exception as e:
        print(f"Error checking schema existence: {e}")
        return False

def create_schema_if_not_exists(engine, schema):
    """
    Create schema if it doesn't exist.
    """
    if not schema_exists(engine, schema):
        create_query = text(f'CREATE SCHEMA IF NOT EXISTS {schema}')
        try:
            with engine.connect() as conn:
                conn.execute(create_query)
                conn.commit()
            print(f"Created schema {schema}.")
        except Exception as e:
            print(f"Error creating schema {schema}: {e}")

def table_exists(engine, schema, table_name):
    """
    Check if table exists in the specified schema.
    """
    query = text(f"""
        SELECT EXISTS (
            SELECT FROM information_schema.tables 
            WHERE table_schema = '{schema}' AND table_name = '{table_name}'
        );
    """)
    try:
        result = pd.read_sql(query, engine).iloc[0, 0]
        return bool(result)
    except Exception as e:
        print(f"Error checking table existence: {e}")
        return False

def ensure_table_columns(engine, sample_df, schema, table_name):
    """
    Dynamically add missing columns to the table to handle new API fields.
    Uses TEXT type for flexibility; creates schema and table if they don't exist.
    """
    # Ensure schema exists
    create_schema_if_not_exists(engine, schema)
    
    df_cols = set(sample_df.columns)
    
    full_table = f"{schema}.{table_name}"
    
    if not table_exists(engine, schema, table_name):
        # Create table first time with initial columns (including supplier and update_time as TEXT for simplicity)
        sample_df_copy = sample_df.copy()
        sample_df_copy['supplier'] = 'temp'
        sample_df_copy['update_time'] = str(datetime.now())
        sample_df_copy.to_sql(table_name, engine, schema=schema, if_exists='replace', index=False, method='multi')
        print(f"Created new table {full_table} with initial columns.")
        return
    
    # Get existing table columns
    query = text(f"""
        SELECT column_name 
        FROM information_schema.columns 
        WHERE table_schema = '{schema}' AND table_name = '{table_name}'
    """)
    try:
        existing_cols = pd.read_sql(query, engine)['column_name'].tolist()
    except Exception as e:
        print(f"Error fetching existing columns: {e}")
        return
    existing_set = set(existing_cols)
    new_cols = df_cols - existing_set
    if new_cols:
        for col in new_cols:
            col_name = f'"{col}"' if ' ' in col or not col[0].isalpha() else col  # Quote if needed
            alter_query = text(f'ALTER TABLE {full_table} ADD COLUMN IF NOT EXISTS {col_name} TEXT')
            try:
                with engine.connect() as conn:
                    conn.execute(alter_query)
                    conn.commit()
            except Exception as e:
                print(f"Error adding column {col}: {e}")
        print(f"Added new columns to {full_table}: {new_cols}")

def save_chunk_to_db(df_chunk, supplier, engine, schema, table_name):
    """
    Append a chunk of data to the database with supplier and update_time.
    """
    if not df_chunk.empty:
        df_chunk = df_chunk.copy()
        df_chunk['supplier'] = supplier
        df_chunk['update_time'] = str(datetime.now())  # String for TEXT
        try:
            df_chunk.to_sql(table_name, engine, schema=schema, if_exists='append', index=False, method='multi')
            print(f"Saved {len(df_chunk)} rows for {supplier}")
        except Exception as e:
            print(f"Error saving chunk for {supplier}: {e}")

def get_detail_fin_report_all_suppliers(dict_api, start_date, end_date):
    """
    Fetch and save reports for all suppliers in chunks to minimize memory usage.
    Handles pagination with rrdid and dynamic schema updates.
    """
    schema = 'reports'
    table_name = 'detail_finance_reports'
    
    # Test DB connection first
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        print("Database connection successful.")
    except Exception as e:
        print(f"Database connection failed: {e}. Check credentials/network.")
        return
    
    for api_key, supplier in dict_api.items():
        print(f"Processing supplier: {supplier}")
        rrdid = 0
        sample_df = None
        total_rows = 0
        
        # First, try to fetch a sample chunk to get columns
        first_df, next_rrdid = fetch_report_chunk(api_key, start_date, end_date, rrdid)
        if first_df is None or first_df.empty:
            print(f"No data or API error for {supplier}")
            continue
        
        sample_df = first_df
        ensure_table_columns(engine, sample_df, schema, table_name)
        save_chunk_to_db(first_df, supplier, engine, schema, table_name)
        total_rows += len(first_df)
        
        # Continue with remaining chunks
        rrdid = next_rrdid
        while rrdid != 0:
            df_chunk, next_rrdid = fetch_report_chunk(api_key, start_date, end_date, rrdid)
            if df_chunk is None or df_chunk.empty:
                break
            save_chunk_to_db(df_chunk, supplier, engine, schema, table_name)
            total_rows += len(df_chunk)
            rrdid = next_rrdid
            time.sleep(60)  # Rate limit: 1 request per minute
        
        print(f"Completed {supplier}: {total_rows} total rows")
    
    print("All suppliers processed.")

if __name__ == "__main__":
    get_detail_fin_report_all_suppliers(dict_api, start_date, end_date)
