import hashlib
import re
import unicodedata

from rapidfuzz.fuzz import ratio, token_set_ratio

from .ft_identity import canonical_sources, source_identity
from .geo_service import haversine


def normalize(value):
    decomposed = unicodedata.normalize("NFKD", value or "")
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(re.findall(r"\w+", plain.casefold()))


def find_source(db, offer):
    row = db.execute(
        """SELECT offer_id, source_name, external_id
           FROM offer_sources WHERE source_name=? AND external_id=?""",
        (offer.source_name, offer.external_id),
    ).fetchone()
    if row:
        return row
    identity = source_identity(offer.source_name, offer.external_id, offer.url)
    if identity:
        sources = canonical_sources(db, identity)
        if sources:
            return min(
                sources, key=lambda source: source["source_name"] != offer.source_name
            )
    return None


def find_similar_offer(db, offer):
    if offer.url:
        row = db.execute(
            "SELECT offer_id FROM offer_sources WHERE url=? ORDER BY id LIMIT 1",
            (offer.url,),
        ).fetchone()
        if row:
            return row[0]
    company = normalize(offer.company_name)
    if not company:
        return None
    city = normalize(offer.location_city)
    title = normalize(offer.title)
    description = normalize(offer.description_full)
    matches = []
    for row in db.execute("""SELECT id,location_city,insee_code,lat,lon,title,description_full,company_normalized
                              FROM offers WHERE company_normalized<>''"""):
        same = (offer.insee_code and offer.insee_code == row["insee_code"]) or (
            city and city == normalize(row["location_city"])
        )
        if not same:
            distance = haversine(offer.lat, offer.lon, row["lat"], row["lon"])
            if distance is None or distance >= 5:
                continue
        company_score = token_set_ratio(company, row["company_normalized"])
        if company_score < 85:
            continue
        title_score = token_set_ratio(title, normalize(row["title"]))
        desc_score = (
            ratio(description, normalize(row["description_full"]))
            if len(description) >= 60
            else 0
        )
        if title_score >= 85 or desc_score >= 88:
            matches.append((company_score + max(title_score, desc_score), row["id"]))
    return max(matches)[1] if matches else None


def apply_blacklist(db, offer_id=None):
    columns = {
        "company": "company_name",
        "contract": "contract_type",
        "keyword_title": "title",
        "keyword_desc": "description_full",
    }
    rules = [
        (columns[r["rule_type"]], normalize(r["pattern"]))
        for r in db.execute("SELECT * FROM blacklist_rules")
    ]
    query = "SELECT id,manual_hidden,is_hidden,company_name,contract_type,title,description_full FROM offers"
    for row in db.execute(
        query if offer_id is None else query + " WHERE id=?",
        () if offer_id is None else (offer_id,),
    ):
        hidden = bool(row["manual_hidden"]) or any(
            pattern and pattern in normalize(row[column]) for column, pattern in rules
        )
        if hidden != bool(row["is_hidden"]):
            db.execute("UPDATE offers SET is_hidden=? WHERE id=?", (hidden, row["id"]))


def sighting(db, run_id, offer_id, source, event):
    db.execute(
        "INSERT INTO offer_sightings(sync_run_id,offer_id,source_name,event_type) VALUES(?,?,?,?)",
        (run_id, offer_id, source, event),
    )


def upsert(db, offer, computed, run_id=None, scope_key=None):
    source = find_source(db, offer)
    offer_id = source["offer_id"] if source else find_similar_offer(db, offer)
    external_id = (
        source["external_id"]
        if source and source["source_name"] == offer.source_name
        else offer.external_id
    )
    data = offer.model_dump(exclude={"source_name", "external_id", "url", "search_target_id", "search_target_ids"})
    data.update(computed, company_normalized=normalize(offer.company_name))
    data = {
        k: v
        for k, v in data.items()
        if v is not None and not (isinstance(v, str) and not v)
    }
    if offer_id is None:
        data["dedup_hash"] = hashlib.sha256(
            (offer.source_name + ":" + offer.external_id).encode()
        ).hexdigest()
        placeholders = ",".join("?" for _ in data)
        offer_id = db.execute(
            f"INSERT INTO offers({','.join(data)}) VALUES({placeholders})",
            tuple(data.values()),
        ).lastrowid
        event = "new"
    else:
        status = db.execute(
            "SELECT status FROM offers WHERE id=?", (offer_id,)
        ).fetchone()[0]
        repost = status == "removed"
        data["status"] = "reposted" if repost or status == "reposted" else "active"
        fields = ",".join(k + "=?" for k in data)
        db.execute(
            f"""UPDATE offers SET {fields},last_seen_at=CURRENT_TIMESTAMP,removed_at=NULL,
                        repost_count=repost_count+? WHERE id=?""",
            (*data.values(), int(repost), offer_id),
        )
        event = "reposted" if repost else "seen"
    source_id = db.execute(
        """INSERT INTO offer_sources(offer_id,source_name,external_id,url) VALUES(?,?,?,?)
                          ON CONFLICT(source_name,external_id) DO UPDATE SET last_seen_at=CURRENT_TIMESTAMP,
                          url=COALESCE(NULLIF(excluded.url,''),offer_sources.url),is_alive=1 RETURNING id""",
        (offer_id, offer.source_name, external_id, offer.url),
    ).fetchone()[0]
    db.execute(
        "UPDATE offer_scope_members SET misses=0 WHERE source_id=?", (source_id,)
    )
    if scope_key:
        db.execute(
            "INSERT OR IGNORE INTO offer_scope_members(source_id,scope_key) VALUES(?,?)",
            (source_id, scope_key),
        )
    sighting(db, run_id, offer_id, offer.source_name, event)
    apply_blacklist(db, offer_id)
    return offer_id, event


def reconcile(db, source_id, scope_key, alive, run_id):
    source = db.execute(
        "SELECT * FROM offer_sources WHERE id=?", (source_id,)
    ).fetchone()
    offer_id = source["offer_id"]
    misses = db.execute(
        """UPDATE offer_scope_members SET misses=CASE WHEN ?=1 THEN 0 ELSE misses+1 END
                            WHERE source_id=? AND scope_key=? RETURNING misses""",
        (alive, source_id, scope_key),
    ).fetchone()[0]
    retired = alive is False or misses >= 2
    db.execute(
        "UPDATE offer_sources SET is_alive=? WHERE id=?", (not retired, source_id)
    )
    # Un autre lien actif et non suspect maintient toute la fiche en activité.
    sources = db.execute(
        """SELECT s.is_alive,COALESCE(MAX(m.misses),0) AS misses FROM offer_sources s
                            LEFT JOIN offer_scope_members m ON m.source_id=s.id WHERE s.offer_id=? GROUP BY s.id""",
        (offer_id,),
    ).fetchall()
    old = db.execute("SELECT status FROM offers WHERE id=?", (offer_id,)).fetchone()[0]
    if not any(s["is_alive"] for s in sources):
        status = "removed"
    elif all(s["misses"] for s in sources if s["is_alive"]):
        status = "to_verify"
    else:
        status = "reposted" if old == "reposted" else "active"
    if status != old:
        db.execute(
            """UPDATE offers SET status=?, removed_at=CASE WHEN ?='removed' THEN CURRENT_TIMESTAMP ELSE NULL END WHERE id=?""",
            (status, status, offer_id),
        )
    sighting(
        db,
        run_id,
        offer_id,
        source["source_name"],
        "removed" if retired else "seen" if alive else "missing",
    )
    return int(status == "removed" and old != status)
