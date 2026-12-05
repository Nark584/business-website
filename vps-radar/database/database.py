"""Conexão com o banco de dados.

Por padrão usa SQLite local para facilitar o desenvolvimento. Para
PostgreSQL, configure ``DATABASE_URL`` no ambiente ou no arquivo ``.env``
(e instale o driver ``psycopg`` — ver requirements.txt).
"""

from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from config import get_settings
from database.models import Base

DATABASE_URL = get_settings().database_url

_engine_options: dict = {"pool_pre_ping": True}
if DATABASE_URL.startswith("sqlite"):
    _engine_options["connect_args"] = {"check_same_thread": False}

engine = create_engine(DATABASE_URL, **_engine_options)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


def init_db() -> None:
    """Cria as tabelas ausentes. Não apaga dados existentes."""
    Base.metadata.create_all(bind=engine)


def get_session():
    """Abre uma sessão; quem chamar deve fechá-la com context manager."""
    return SessionLocal()
