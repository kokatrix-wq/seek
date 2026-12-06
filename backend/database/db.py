import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from backend.config import DATA, DEFAULTS


@contextmanager
def connect():
    db = sqlite3.connect(DATA / "app.db", timeout=30)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            yield db
    finally:
        db.close()


def setting(key):
    with connect() as db:
        row = db.execute(
            "SELECT value_json FROM settings WHERE key=?", (key,)
        ).fetchone()
    return {**DEFAULTS[key], **(json.loads(row[0]) if row else {})}


def init_db():
    for name in ("", "uploads", "exports", "cache"):
        (DATA / name).mkdir(parents=True, exist_ok=True)
    with connect() as db:
        first_log = not db.execute("SELECT 1 FROM sqlite_master WHERE name='activity_log'").fetchone()
        first_library = not db.execute("SELECT 1 FROM sqlite_master WHERE name='cv_library'").fetchone()
        db.executescript(
            Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
        )
        if any(col["name"] == "next_followup_at" for col in db.execute("PRAGMA table_info(applications)")):
            db.execute("UPDATE applications SET status='applied' WHERE status='followed_up'")
            db.execute("ALTER TABLE applications DROP COLUMN next_followup_at")
            db.execute("""UPDATE settings SET value_json=json_remove(value_json,'$.followup_days')
                          WHERE key='ui_config'""")
        if first_library:
            db.execute("""INSERT INTO cv_library(name,document_id,saved_at)
                       SELECT coalesce(nullif(title,''),'CV') || ' · n° ' || id, id, created_at
                       FROM generated_documents WHERE doc_type IN ('cv_master','cv_tailored')""")
        db.executemany(
            "INSERT OR IGNORE INTO settings(key,value_json) VALUES(?,?)",
            [(k, json.dumps(v)) for k, v in DEFAULTS.items()],
        )
        db.execute(
            "UPDATE sync_runs SET status='failed',finished_at=CURRENT_TIMESTAMP, errors_json=? WHERE status='running'",
            (json.dumps(["Synchronisation interrompue au dernier arrêt."]),),
        )
        if first_log:
            db.execute("""INSERT INTO activity_log(created_at,level,event,detail)
                SELECT seen_at,'info','Offre n° '||offer_id,source_name||' · '||event_type FROM offer_sightings
                UNION ALL
                SELECT coalesce(finished_at,started_at),CASE status WHEN 'failed' THEN 'erreur'
                    WHEN 'partial' THEN 'avertissement' ELSE 'info' END,
                    'Collecte n° '||id, status||' · '||coalesce(errors_json,'[]') FROM sync_runs
                ORDER BY 1""")
