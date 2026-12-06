import base64
import hashlib
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pymupdf as fitz
from docx import Document
from fastapi import HTTPException

from backend import config
from backend.database.db import connect

MIME = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}


def ingest(filename, data):
    filename = Path(filename).name
    ext = Path(filename).suffix.lower()
    mime = MIME.get(ext)
    if not mime or not data:
        raise HTTPException(422, "Format non pris en charge ou document vide.")
    digest = hashlib.sha256(data).hexdigest()
    image = mime.startswith("image/")
    try:
        if image:
            import PIL.Image

            with PIL.Image.open(BytesIO(data)) as img:
                if PIL.Image.MIME.get(img.format) != mime:
                    raise ValueError()
                img.verify()
            value = f"data:{mime};base64," + base64.b64encode(data).decode("ascii")
        elif ext == ".pdf":
            with fitz.open(stream=data, filetype="pdf") as doc:
                value = "\n".join(page.get_text(sort=True) for page in doc)
        elif ext == ".docx":
            doc = Document(BytesIO(data))
            value = "\n".join(
                [p.text for p in doc.paragraphs]
                + [
                    cell.text
                    for table in doc.tables
                    for row in table.rows
                    for cell in row.cells
                ]
            )
        else:
            value = data.decode("utf-8-sig")
    except Exception:
        raise HTTPException(
            422, f"Document illisible ou protégé : {filename}"
        ) from None
    if not value.strip():
        raise HTTPException(
            422, "Aucun texte lisible. Pour un scan, importez ses pages en images."
        )
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT id FROM source_documents WHERE file_hash=?", (digest,)
        ).fetchone()
        if row:
            return {"id": row["id"], "filename": filename, "duplicate": True}
        directory = config.DATA / "uploads"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / (uuid4().hex + ext)
        try:
            path.write_bytes(data)
            rowid = db.execute(
                """INSERT INTO source_documents
                (filename,mime_type,file_path,file_hash,extracted_text,is_image,uploaded_at)
                VALUES (?,?,?,?,?,?,CURRENT_TIMESTAMP)""",
                (filename, mime, str(path), digest, value, image),
            ).lastrowid
            db.commit()
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return {"id": rowid, "filename": filename, "duplicate": False}
