import csv
import io
import json
import re
import zipfile

from backend.config import ROOT
from backend.database.db import connect

OPEN_DATA = "https://api.francetravail.fr/api-nomenclatureemploi/v1/open-data/json"
SEED = ROOT / "backend/data/rome_fallback_seed.json"


def official(row):
    skills = [
        item
        for group in (row.get("competences") or {})
        .get("savoir_faire", {})
        .get("enjeux", [])
        for item in group.get("items", [])
    ]
    skills.sort(key=lambda i: i.get("coeur_metier") != "Principale")
    return dict(
        code_rome=row["rome"]["code_rome"],
        libelle=row["rome"]["intitule"],
        definition=row.get("definition") or "",
        acces_metier=row.get("acces_metier") or "",
        appellations=[i["libelle"] for i in row.get("appellations") or []],
        competences=[i["libelle"] for i in skills],
    )


def parse_file(raw, name):
    if zipfile.is_zipfile(io.BytesIO(raw)):
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            target = next(
                (
                    f
                    for f in archive.infolist()
                    if "fiche_emploi_metier" in f.filename
                    and f.filename.endswith(".json")
                ),
                None,
            )
            if not target or target.file_size > 100_000_000:
                raise ValueError("Archive ROME non reconnue.")
            raw, name = archive.read(target), target.filename
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin1")
    if name.lower().endswith(".csv"):
        rows = list(
            csv.DictReader(
                io.StringIO(text),
                dialect=csv.Sniffer().sniff(text[:4096], delimiters=",;\t"),
            )
        )
    else:
        rows = json.loads(text)
    if not isinstance(rows, list) or not rows:
        raise ValueError("Une liste de fiches ROME est attendue.")
    result = []
    for row in rows:
        if isinstance(row.get("rome"), dict):
            row = official(row)
        code = str(row.get("code_rome") or "").upper()
        title = str(row.get("libelle") or row.get("intitule") or "")
        if not re.fullmatch(r"[A-Z]\d{4}", code) or not title.strip():
            raise ValueError("Chaque fiche doit comporter code_rome et libelle.")
        item = dict(
            code_rome=code,
            libelle=title,
            definition=row.get("definition") or "",
            acces_metier=row.get("acces_metier") or "",
        )
        for key in ["appellations", "competences"]:
            value = row.get(key) or []
            if isinstance(value, str):
                value = (
                    json.loads(value)
                    if value.lstrip().startswith("[")
                    else value.split("|")
                )
            if not isinstance(value, list) or not all(
                isinstance(s, str) for s in value
            ):
                raise ValueError(
                    "Appellations et compétences doivent être des listes de texte."
                )
            item[key] = value
        result.append(item)
    return result


def store(rows, encode=True):
    from backend.services.embeddings import pack, similarities

    vectors = similarities("", [search_text(r) for r in rows])[1] if encode else None
    with connect() as db:
        db.executemany(
            """INSERT INTO rome_referentiel(code_rome,libelle,definition,acces_metier,appellations_json,competences_json,embedding)
        VALUES(?,?,?,?,?,?,?) ON CONFLICT(code_rome) DO UPDATE SET libelle=excluded.libelle,definition=excluded.definition,
        acces_metier=excluded.acces_metier,appellations_json=excluded.appellations_json,competences_json=excluded.competences_json,
        embedding=excluded.embedding,updated_at=CURRENT_TIMESTAMP""",
            [
                (
                    r["code_rome"],
                    r["libelle"],
                    r["definition"],
                    r["acces_metier"],
                    json.dumps(r["appellations"], ensure_ascii=False),
                    json.dumps(r["competences"], ensure_ascii=False),
                    pack(vectors[i]) if encode else None,
                )
                for i, r in enumerate(rows)
            ],
        )
    return len(rows)


def search_text(row):
    return " ".join(
        [row["libelle"]] * 3
        + row["appellations"]
        + [row["definition"]]
        + row["competences"]
    )


def seed():
    with connect() as db:
        empty = not db.execute("SELECT 1 FROM rome_referentiel LIMIT 1").fetchone()
    if empty:
        store(json.loads(SEED.read_text(encoding="utf-8")), encode=False)
