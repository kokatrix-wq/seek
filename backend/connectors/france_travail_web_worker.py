import json
import math
import sys
from pathlib import Path

from playwright.sync_api import (
    Error as PlaywrightError,
)
from playwright.sync_api import (
    TimeoutError as PlaywrightTimeout,
)
from playwright.sync_api import (
    sync_playwright,
)

from backend.database.db import connect
from backend.services.ft_identity import known_offer
from backend.services.scan_journal import ScanJournal

from .base import ConnectorError
from .france_travail_web_browser import RADII, BrowserSearch, search_radius


def target_keyword(target):
    title = (target.get("title") or "").strip()
    if title:
        return title
    code = (target.get("rome_code") or "").strip().upper()
    if code:
        with connect() as db:
            row = db.execute(
                "SELECT libelle FROM rome_referentiel WHERE code_rome=?", (code,)
            ).fetchone()
        if row:
            return row["libelle"]
    return ""


def collect_in_browser(search, request, emit):
    scope = request["scope"]
    radius = search_radius(scope["radius_km"])
    if scope["radius_km"] > RADII[-1]:
        emit({"warning": f"France Travail (Web) limite la recherche à {RADII[-1]} km."})
    targets = sorted(
        scope["targets"], key=lambda target: target.get("priority_tier") or 4
    )
    journal = ScanJournal(**request["journal"]) if "journal" in request else None
    if journal:
        targets.sort(key=lambda t: journal.page(t["id"])[2])
    emitted = {}
    remaining_details = request["max_details"]
    for index, target in enumerate(targets):
        keyword = target_keyword(target)
        if not keyword:
            emit(
                {
                    "warning": "Un métier France Travail (Web) n’a pas d’intitulé de recherche."
                }
            )
            continue
        tid = target.get("id")
        cursor = journal.page(tid)[0] if journal else {}
        traversed = set(cursor.get("refs", []))
        # Replay the public result list by identity; its order can change between scans.
        observed = set()
        batch = {}
        budget = request["max_offers_per_target"]
        if journal:
            emit({"progress": f"{keyword} · début du parcours des pages."})
            journal.save_page(tid, [], cursor)
        search.enter_search(keyword, scope["home"], radius, request["freshness_days"])
        while True:
            cards = search.read_cards()
            fresh = {key: card for key, card in cards.items() if key not in traversed}
            batch.update(fresh)
            traversed.update(fresh)
            button = search.next_button()
            complete = button.count() == 0
            if journal:
                journal.save_page(
                    tid,
                    fresh.values(),
                    {} if complete else {"refs": sorted(traversed)},
                    complete=complete,
                )
            if complete:
                break
            if len(batch) >= budget:
                emit(
                    {
                        "warning": f"{keyword} · limite de {budget} cartes atteinte, pagination à poursuivre."
                    }
                )
                break
            if observed and not cards.keys() - observed:
                raise ConnectorError(
                    "La pagination France Travail (Web) ne fournit plus de résultats distincts."
                )
            observed.update(cards)
            search.next_page(button)
        if journal:
            emit(
                {
                    "progress": f"{keyword} · {len(batch)} nouvelles références parcourues · "
                    + ("fin des résultats." if complete else "reprise enregistrée.")
                }
            )
        share = math.ceil(remaining_details / (len(targets) - index))
        missing = 0
        for card in journal.pending(tid) if journal else batch.values():
            key = card.external_id
            associations = set(card.search_target_ids)
            if tid is not None:
                associations.add(tid)
            if key in emitted:
                offer = emitted[key]
                if associations.issubset(offer.search_target_ids):
                    continue
                associations.update(offer.search_target_ids)
            else:
                offer = known_offer(key) if key in batch else None
                if not offer:
                    if share <= 0:
                        missing += 1
                        continue
                    remaining_details -= 1
                    share -= 1
                    if journal:
                        journal.attempted(card)
                    offer = search.full_offer(card)
                    if offer is None:
                        if journal and getattr(search, "expired", False):
                            with connect() as db:
                                journal.mark(db, card, "expirée")
                        else:
                            missing += 1
                        continue
            offer.search_target_id = tid
            offer.search_target_ids = sorted(associations)
            emitted[key] = offer
            emit({"offer": offer.model_dump(mode="json")})
        if missing:
            emit(
                {
                    "warning": f"{keyword} · limite ou détail indisponible, {missing} fiche(s) à vérifier."
                }
            )


def main(request, emit):
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                search = BrowserSearch(browser)
                try:
                    collect_in_browser(search, request, emit)
                finally:
                    if retry_after := getattr(search, "retry_after", None):
                        emit({"retry_after": retry_after})
            finally:
                browser.close()
    except ConnectorError as exc:
        emit({"warning": str(exc)})
    except PlaywrightTimeout:
        emit(
            {
                "warning": "France Travail (Web) ne répond pas dans le délai de chargement."
            }
        )
    except PlaywrightError as exc:
        if "Executable doesn't exist" in str(exc):
            emit(
                {
                    "warning": "Chromium Playwright est introuvable. Installez Chromium dans l’environnement Seek."
                }
            )
        else:
            emit(
                {
                    "warning": "Le navigateur France Travail (Web) a interrompu la collecte."
                }
            )


if __name__ == "__main__" and sys.stdin.buffer.read(1) == b"1":
    request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    with Path(sys.argv[2]).open(
        "w", encoding="utf-8", newline="\n", buffering=1
    ) as output:
        main(
            request,
            lambda event: print(json.dumps(event, ensure_ascii=False), file=output),
        )
