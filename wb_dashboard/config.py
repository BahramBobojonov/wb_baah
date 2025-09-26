import os
from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
import gspread
from google.oauth2.service_account import Credentials

load_dotenv()

# Postgres Configuration
POSTGRES_HOST = os.getenv('POSTGRES_HOST', 'localhost')
POSTGRES_PORT = os.getenv('POSTGRES_PORT', '5432')
POSTGRES_USER = os.getenv('POSTGRES_USER', 'postgres')
POSTGRES_PASSWORD = os.getenv('POSTGRES_PASSWORD', 'Dadajonim99')
POSTGRES_DATABASE = os.getenv('POSTGRES_DATABASE', 'postgres')

DATABASE_URL = f"postgresql://{POSTGRES_USER}:{POSTGRES_PASSWORD}@{POSTGRES_HOST}:{POSTGRES_PORT}/{POSTGRES_DATABASE}"
engine = create_engine(DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

# Google Sheets Configuration
SHEETS_ID = os.getenv('GOOGLE_SHEETS_ID', '15thyGyoR3qUud50Z1L7nwaN6aNob6rqwF4qA4w1UfnQ')
CREDENTIALS_FILE = os.getenv('GOOGLE_CREDENTIALS_FILE', 'cred.json')

def get_google_client():
    """Initialize Google Sheets client using service account."""
    if not os.path.exists(CREDENTIALS_FILE):
        raise FileNotFoundError(f"Credentials file {CREDENTIALS_FILE} not found. Please place it in the project root.")
    
    scope = ['https://spreadsheets.google.com/feeds', 'https://www.googleapis.com/auth/drive']
    creds = Credentials.from_service_account_file(CREDENTIALS_FILE, scopes=scope)
    return gspread.authorize(creds)

def get_wb_api_key():
    """Retrieve WB API key from Google Sheets."""
    try:
        client = get_google_client()
        sheet = client.open_by_key(SHEETS_ID).worksheet('Инвесторы')  # Sheet 'Инвесторы'
        api_keys = sheet.col_values(5)  # Column E (5) for API keys, list of keys
        api_key = api_keys[0] if api_keys else None  # First key; extend for selection
        if not api_key:
            raise ValueError("API key not found in Google Sheets A1 cell.")
        return api_key.strip()
    except Exception as e:
        raise RuntimeError(f"Failed to retrieve WB API key from Google Sheets: {e}")

# WB API Configuration
WB_BASE_URL = "https://statistics-api.wildberries.ru/"
WB_HEADERS = {
    "Authorization": f"Bearer {get_wb_api_key()}",
    "Content-Type": "application/json"
}

# Available WB API Methods (hardcoded for now; can be extended dynamically)
AVAILABLE_METHODS = [

    "/api/v5/supplier/reportDetailByPeriod",  # Reports by period
]

# Logging setup
import logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)