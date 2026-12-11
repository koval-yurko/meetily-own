from fastapi import HTTPException, Request

from .db import DatabaseNotReady


def get_db(request: Request):
    """1 SQLite connection per request; 503 while the app has not created the database file."""
    try:
        conn = request.app.state.db.connect()
    except DatabaseNotReady:
        raise HTTPException(503, "The database is not initialized yet")
    try:
        yield conn
    finally:
        conn.close()
