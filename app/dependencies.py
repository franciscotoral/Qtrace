"""One transaction per request. Serialize writes before reading decision state."""

import sqlite3

from fastapi import HTTPException, Request

from . import db


def get_con(request: Request):
    con = db.connect()
    try:
        con.execute(
            "BEGIN IMMEDIATE"
            if request.method in {"POST", "PUT", "PATCH", "DELETE"}
            else "BEGIN"
        )
        yield con
        con.commit()
    except sqlite3.IntegrityError:
        con.rollback()
        raise HTTPException(
            409, "Record conflicts with existing data; refresh and check the references"
        ) from None
    except sqlite3.OperationalError as exc:
        con.rollback()
        if "locked" in str(exc):
            raise HTTPException(
                409, "Another update is in progress; retry shortly"
            ) from None
        raise
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
