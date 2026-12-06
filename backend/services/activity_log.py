import logging
import sqlite3

from backend.database.db import connect


def record(event, detail="", level="info"):
    try:
        with connect() as db:
            db.execute(
                "INSERT INTO activity_log(event,detail,level) VALUES(?,?,?)",
                (event, detail, level),
            )
    except sqlite3.Error:
        logging.getLogger(__name__).exception("Écriture du journal impossible")
