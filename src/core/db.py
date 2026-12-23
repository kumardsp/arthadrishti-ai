import os

from dotenv import load_dotenv
from sqlalchemy import create_engine, text

load_dotenv()

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+psycopg://artha_admin:artha_secure_local_2026@localhost:5432/arthadrishti"
)

engine = create_engine(DATABASE_URL, pool_pre_ping=True, future=True)

def verify_connection() -> bool:
    with engine.connect() as conn:
        res = conn.execute(text("SELECT 1")).scalar()
        return res == 1
