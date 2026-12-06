import asyncio
import hashlib
import json
import re
from dataclasses import replace
from datetime import UTC, datetime

from rapidfuzz.fuzz import token_set_ratio

from backend.connectors.base import ConnectorError, SearchScope
from backend.connectors.france_travail import FranceTravailConnector
from backend.connectors.jobspy_connector import JobSpyConnector
from backend.database.db import connect, setting

from .activity_log import record
from .deduplicator import normalize, reconcile, upsert
from .ft_identity import WEB_SOURCE, source_identity
from .geo_service import autocomplete, haversine, postal_municipality, route_minutes
from .scan_journal import ScanJournal

ARRONDISSEMENT_CITIES = {"paris": "75056", "lyon": "69123", "marseille": "13055"}


def current_scope(radius=None, db=None):
    home = setting("home_location")
    query = """SELECT id,title,rome_code,priority_tier,required,preferred FROM target_jobs
               LEFT JOIN target_filters ON id=target_id WHERE is_selected=1"""
    if db is None:
        with connect() as reader:
            targets = list(map(dict, reader.execute(query)))
    else:
        targets = list(map(dict, db.execute(query)))
    for t in targets:
        for key in ("required","preferred"):
            t[key] = json.loads(t[key] or "[]")
    return SearchScope(home, radius or home.get("default_radius_km") or 70, targets)


def refresh_target_scores(db):
    """Keep stored radar priorities in sync with edits to the target list."""
    from types import SimpleNamespace

    scope = current_scope(db=db)
    for row in db.execute("SELECT id,title,rome_code,lat,lon,published_at,semantic_score FROM offers"):
        offer = SimpleNamespace(**dict(row))
        scores = score_details(offer, scope, offer.semantic_score or 0, None)
        db.execute(
            """UPDATE offers SET matched_target_job_id=?,priority_tier=?,composite_score=? WHERE id=?""",
            (scores["matched_target_job_id"], scores["priority_tier"], scores["composite_score"], offer.id),
        )


def scope_key(scope):
    identity = [scope.home.get(k) for k in ("insee_code", "city", "lat", "lon")]
    identity.extend(
        [
            scope.radius_km,
            sorted((r["rome_code"] or "", r["title"]) for r in scope.targets),
        ]
    )
    return hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()


def scores_for(offers):
    with connect() as db:
        row = db.execute(
            "SELECT profile_json FROM master_profile WHERE is_current=1"
        ).fetchone()
    if not row or not offers:
        return [(0, None) for _ in offers]
    from .embeddings import similarities

    profile = json.loads(row[0])
    profile_text = json.dumps(
        {
            k: v
            for k, v in profile.items()
            if k not in {"identity", "audit_notes", "contact", "phone", "email"}
        },
        ensure_ascii=False,
    )
    scores, vectors = similarities(
        profile_text, [o.title + " " + o.description_full for o in offers]
    )
    return [
        (
            round(max(0, min(1, float(score))) * 100, 2),
            vector.astype("float32").tobytes(),
        )
        for score, vector in zip(scores, vectors)
    ]


def term_results(offer, target):
    evidence = normalize(" ".join(str(getattr(offer,k,"") or "") for k in
                         ("title","description_full","remote_policy","working_time","contract_type")))
    results = {}
    for mode in ("required","preferred"):
        results[mode] = {}
        for term in target.get(mode) or []:
            phrase = re.escape(normalize(term))
            found = bool(phrase and re.search(rf"\b{phrase}\b",evidence))
            negative = re.search(rf"\b(?:sans|pas de|aucun) {phrase}\b|\b{phrase} (?:interdit|impossible|non autorise)\b",evidence)
            results[mode][term] = "mention contraire" if negative else "mention trouvée" if found else "non renseigné"
    return results


def score_details(offer, scope, semantic, vector, matched_target=None):
    candidates = []
    for target in scope.targets:
        similarity = (
            100
            if offer.rome_code and offer.rome_code == target["rome_code"]
            else token_set_ratio(normalize(offer.title), normalize(target["title"]))
        )
        if similarity >= 65:
            candidates.append((similarity, -target["priority_tier"], target["id"]))
    selected = max(candidates) if candidates else None
    if matched_target is not None:
        selected = (100, -matched_target["priority_tier"], matched_target["id"])
    tier = -selected[1] if selected else None
    distance = haversine(
        scope.home.get("lat"), scope.home.get("lon"), offer.lat, offer.lon
    )
    freshness = 0
    if offer.published_at:
        try:
            published = datetime.fromisoformat(
                offer.published_at.replace("Z", "+00:00")
            )
            age = max(0, (datetime.now(UTC).date() - published.date()).days)
            freshness = max(0, 100 * (1 - age / 30))
        except ValueError:
            pass
    penalty = min(100, 100 * distance / scope.radius_km) if distance else 0
    score = (
        0.4 * {1: 100, 2: 70, 3: 40}.get(tier, 0)
        + 0.35 * semantic
        + 0.15 * freshness
        - 0.1 * penalty
    )
    return dict(
        distance_km=distance,
        priority_tier=tier,
        matched_target_job_id=selected[2] if selected else None,
        composite_score=round(max(0, min(100, score)), 2),
        semantic_score=semantic,
        embedding=vector,
    )


def matching_municipality(places, offer):
    city = normalize(offer.location_city)
    parent_code = ARRONDISSEMENT_CITIES.get(city)
    check_arrondissements = (
        parent_code and offer.postal_code and offer.insee_code in {"", parent_code}
    )
    if offer.insee_code and not check_arrondissements:
        places = [
            place for place in places if place.get("insee_code") == offer.insee_code
        ]
    else:
        if offer.postal_code:
            places = [
                place
                for place in places
                if place.get("postal_code") == offer.postal_code
            ]
        if city:
            exact = [
                place
                for place in places
                if normalize(place.get("city")) == city
                and (
                    not offer.insee_code or place.get("insee_code") == offer.insee_code
                )
            ]
            if check_arrondissements:
                borough = re.compile(rf"{city} \d+(?:er|e|eme)? arrondissement")
                districts = [
                    place
                    for place in places
                    if borough.fullmatch(normalize(place.get("city")))
                ]
                places = districts or exact
            else:
                places = exact
    coordinates = {(place.get("lat"), place.get("lon")) for place in places}
    if len(coordinates) == 1:
        return coordinates.pop()
    return None


async def prepare(
    offers, scope, within_radius=False, *, strict_radius=False, warnings=None, outcomes=None
):
    if scope.home.get("lat") is not None and (
        not strict_radius or scope.home.get("lon") is not None
    ):
        for offer in offers:
            needs_location = offer.lat is None or strict_radius and offer.lon is None
            query = (offer.postal_code + " " + offer.location_city).strip()
            if needs_location and query:
                try:
                    places = await autocomplete(query, municipality=True)
                except ConnectorError:
                    places = []
                if strict_radius:
                    coordinates = matching_municipality(places, offer)
                    if not coordinates and not offer.insee_code and normalize(offer.location_city) not in ARRONDISSEMENT_CITIES:
                        coordinates = await postal_municipality(offer.location_city,offer.postal_code)
                    if coordinates:
                        offer.lat, offer.lon = coordinates
                elif places:
                    offer.lat, offer.lon = places[0]["lat"], places[0]["lon"]
    if strict_radius:
        eligible = []
        unknown = 0
        for offer in offers:
            distance = haversine(
                scope.home.get("lat"),
                scope.home.get("lon"),
                offer.lat,
                offer.lon,
                rounded=False,
            )
            if outcomes is not None and (distance is None or distance > scope.radius_km):
                outcomes[offer.external_id] = "coordonnées incertaines" if distance is None else "hors rayon"
            if distance is None:
                unknown += 1
            elif distance <= scope.radius_km:
                eligible.append(offer)
        if unknown and warnings is not None:
            warnings.append(
                f"Offres exclues du filtre de rayon faute de coordonnées fiables "
                f"(domicile ou lieu de travail) : {unknown}."
            )
        offers = eligible
    scores = await asyncio.to_thread(scores_for, offers)
    prepared = []
    targets = {t["id"]:t for t in scope.targets}
    filtered = 0
    for offer, (semantic, vector) in zip(offers, scores):
        computed = score_details(offer, scope, semantic, vector)
        ids = offer.search_target_ids or [offer.search_target_id or computed["matched_target_job_id"]]
        candidates = [targets[tid] for tid in ids if tid in targets]
        if within_radius and candidates:
            reports = []
            matches = []
            for target in candidates:
                checks = term_results(offer, target)
                reports.append({"id": target["id"], "métier": target["title"], **checks})
                if all(value == "mention trouvée" for value in checks["required"].values()):
                    bonus = min(10, 2 * list(checks["preferred"].values()).count("mention trouvée"))
                    matches.append((target, bonus, reports[-1]))
            if outcomes is not None:
                for report in reports:
                    if any(value != "mention trouvée" for value in report["required"].values()):
                        outcomes[(offer.external_id, report["id"])] = "critère obligatoire absent"
            if not matches:
                filtered += 1
                continue
            target, bonus, report = min(matches, key=lambda match: (
                match[0]["priority_tier"], -match[1], match[0]["id"]))
            if offer.search_target_ids:
                computed = score_details(offer, scope, semantic, vector, matched_target=target)
            if offer.search_target_ids or target.get("required") or target.get("preferred"):
                computed["filter_report"] = {**report, "métiers": reports}
            computed["composite_score"] = min(100, computed["composite_score"] + bonus)
        if (
            within_radius
            and not strict_radius
            and computed["distance_km"] is not None
            and computed["distance_km"] > scope.radius_km
        ):
            continue
        prepared.append((offer, computed))
    if filtered:
        record("Critères métier", f"{filtered} offre(s) écartée(s) : mention exigée non confirmée.")
    return prepared


async def routes(rows, home):
    for offer_id, offer in rows:
        minutes = await route_minutes(home, offer.lat, offer.lon)
        if minutes is not None:
            with connect() as db:
                db.execute(
                    "UPDATE offers SET drive_time_min=? WHERE id=? AND lat=? AND lon=?",
                    (minutes, offer_id, offer.lat, offer.lon),
                )


def web_connector(freshness_days, max_details):
    from backend.connectors.france_travail_web import FranceTravailWebConnector

    return FranceTravailWebConnector(
        freshness_days=freshness_days, max_details=max_details
    )


async def collect_batches(connector, scope):
    if not hasattr(connector,"collect_stream"):
        yield await connector.collect(scope)
        return
    queue = asyncio.Queue()
    async def produce():
        try:
            await connector.collect_stream(scope,queue.put_nowait)
        finally:
            queue.put_nowait(None)
    producer = asyncio.create_task(produce())
    try:
        while (batch := await queue.get()) is not None:
            yield batch
        await producer
    finally:
        if not producer.done():
            producer.cancel()
        await asyncio.gather(producer,return_exceptions=True)


_active_scans = set()


def stop_scans():
    for task in _active_scans:
        task.cancel("Arrêt de SEEK")


async def synchronize(run_id, names, scope, freshness_days=14, max_details=80):
    task = asyncio.create_task(_collect_sources(run_id, names, scope, freshness_days, max_details))
    _active_scans.add(task)
    try:
        await task
    except (Exception, asyncio.CancelledError) as exc:
        interrupted = isinstance(exc, asyncio.CancelledError)
        reason = "Collecte interrompue à la fermeture de SEEK." if interrupted else f"Synchronisation interrompue ({type(exc).__name__})."
        with connect() as db:
            db.execute("""UPDATE sync_runs SET status='failed',finished_at=CURRENT_TIMESTAMP,
                errors_json=json_insert(errors_json,'$[#]',?) WHERE id=? AND status='running'""",
                (reason, run_id))
        if not interrupted or asyncio.current_task().cancelling():
            raise
    finally:
        _active_scans.discard(task)


async def _collect_sources(run_id, names, scope, freshness_days, max_details):
    key = scope_key(scope)
    errors = []
    success = 0
    route_rows = []
    for index, name in enumerate(names):
        event = f"Collecte {name} · n° {run_id}"
        record(event, "Démarrage")
        previous_errors = len(errors)
        summary = ""
        journal = None
        try:
            is_web = name == WEB_SOURCE
            if is_web:
                connector = web_connector(freshness_days, max_details)
                collection_scope = replace(
                    scope,
                    targets=sorted(
                        scope.targets, key=lambda target: target["priority_tier"] or 3
                    ),
                )
            else:
                connector = (
                    FranceTravailConnector()
                    if name == "france_travail"
                    else JobSpyConnector(name)
                )
                collection_scope = scope
            counts = {"new": 0, "seen": 0, "reposted": 0}
            if name != "france_travail":
                journal = ScanJournal.for_search(scope, name, run_id, freshness_days if is_web else None)
                connector.journal = journal
                connector.run_id = run_id
            offers = []
            async for batch in collect_batches(connector,collection_scope):
                offers.extend(batch)
                for start in range(0,len(batch),8):
                    chunk = batch[start:start+8]
                    outcomes = {}
                    prepared = await prepare(chunk,scope,within_radius=True,strict_radius=True,warnings=errors,outcomes=outcomes)
                    with connect() as db:
                        db.execute("BEGIN IMMEDIATE")
                        if journal:
                            for offer in chunk:
                                for target in offer.search_target_ids:
                                    state = outcomes.get((offer.external_id, target),outcomes.get(offer.external_id, "confirmée"))
                                    journal.mark(db, offer.model_copy(update={"search_target_ids": [target]}), state)
                        for offer,computed in prepared:
                            report = computed.pop("filter_report",None)
                            oid,kind = upsert(db,offer,computed,run_id,key)
                            if report:
                                db.execute("INSERT OR REPLACE INTO offer_filter_reports VALUES(?,?)",(oid,json.dumps(report,ensure_ascii=False)))
                            else:
                                db.execute("DELETE FROM offer_filter_reports WHERE offer_id=?",(oid,))
                            counts[kind] += 1
                            route_rows.append((oid,offer))
                            column = {"new":"new_count","seen":"updated_count","reposted":"reposted_count"}[kind]
                            db.execute(f"UPDATE sync_runs SET {column}={column}+1 WHERE id=?", (run_id,))
                    await asyncio.sleep(0)
            warnings = list(getattr(connector, "warnings", []))
            errors.extend(warnings)
            missing = []
            if not is_web and connector.exhaustive and not warnings:
                with connect() as db:
                    old = db.execute(
                        """SELECT s.id,s.external_id,s.url
                           FROM offer_sources s JOIN offer_scope_members m ON m.source_id=s.id
                           WHERE s.source_name=? AND m.scope_key=? AND s.is_alive=1""",
                        (name, key),
                    ).fetchall()
                seen = {
                    source_identity(name, offer.external_id, offer.url)
                    or offer.external_id
                    for offer in offers
                }
                for source in old:
                    external_id = source["external_id"]
                    identity = source_identity(name, external_id, source["url"])
                    if (identity or external_id) not in seen:
                        missing.append(
                            (
                                source["id"],
                                await connector.check_offer_alive(external_id),
                            )
                        )
            with connect() as db:
                removed = sum(reconcile(db, source_id, key, alive, run_id) for source_id, alive in missing)
                db.execute("UPDATE sync_runs SET removed_count=removed_count+? WHERE id=?",(removed,run_id))
            success += 1
            summary = f"{counts['new']} nouvelle(s), {counts['seen']} revue(s), {counts['reposted']} republiée(s), {removed} retirée(s)."

        except Exception as exc:
            detail = (
                str(exc)
                if isinstance(exc, ConnectorError)
                else f"Collecte interrompue ({type(exc).__name__})."
            )
            errors.append(f"{name} — {detail}")
        if name != "france_travail" and journal:
            for target in scope.targets:
                totals = journal.summary(target["id"])
                counts_text = ", ".join(f"{n} {state}" for state,n in totals.items())
                record(event, f"{target['title']} · {sum(totals.values())} référence(s) · {counts_text or 'aucune'}.")
                if totals.get("à vérifier"):
                    errors.append(f"{target['title']} · {totals['à vérifier']} fiche(s) à vérifier.")
        source_errors = errors[previous_errors:]
        record(event, " ".join([summary, *source_errors]).strip(),
               "avertissement" if source_errors and summary else "erreur" if source_errors else "info")
        with connect() as db:
            db.execute(
                "UPDATE sync_runs SET progress=?,errors_json=? WHERE id=?",
                (
                    round(100 * (index + 1) / len(names)),
                    json.dumps(errors, ensure_ascii=False),
                    run_id,
                ),
            )
    status = "completed" if not errors else "partial" if success else "failed"
    with connect() as db:
        purged = db.execute("""DELETE FROM offers
            WHERE julianday(published_at) < julianday('now', '-60 days')
              AND coalesce(is_favorite, 0) = 0
              AND NOT EXISTS (SELECT 1 FROM applications WHERE offer_id=offers.id)""").rowcount
        db.execute(
            "UPDATE sync_runs SET status=?, finished_at=CURRENT_TIMESTAMP WHERE id=?",
            (status, run_id),
        )

    record(f"Nettoyage · collecte n° {run_id}", f"{purged} offre(s) de plus de 60 jours supprimée(s).")
    await routes(route_rows, scope.home)
