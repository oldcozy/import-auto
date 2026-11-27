from sqlalchemy import inspect

from app.db import Base, engine


def test_schema_matches_models():
    tables = set(inspect(engine).get_table_names())
    assert set(Base.metadata.tables) <= tables
    assert "alembic_version" in tables
