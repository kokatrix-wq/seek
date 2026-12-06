import asyncio
import hashlib
import json
import math
import subprocess
import sys
import time

import httpx

from backend.database.db import connect
from backend.services.activity_log import record
from backend.services.scan_journal import ScanJournal

from .active_listing import ListingBlocked, listing_state
from .base import BaseJobConnector, ConnectorError, NormalizedOffer

RESULT_LIMIT = 75
SITES = ("hellowork", "indeed", "linkedin")


def worker(request):
    try:
        from jobspy import scrape_jobs
    except ImportError:
        return {"error": "Installez le module python-jobspy dans .venv."}
    site = request["site"]
    frame = scrape_jobs(
        site_name=[site],
        search_term=request["title"],
        location=request["city"],
        distance=max(1, round(request["radius"] / 1.609344)),
        fetch_description=False,
        country_indeed="france",
        results_wanted=RESULT_LIMIT,
        offset=request.get("offset", 0),
        hours_old=request.get("hours_old"),
        verbose=0,
    )
    payload = {"rows": json.loads(frame.to_json(orient="records", date_format="iso"))}
    if frame.attrs.get("errors"):
        if frame.empty:
            return {
                "error": f"{site} a interrompu la collecte avant de renvoyer des offres."
            }
        payload["warning"] = (
            f"{site} a interrompu la recherche. Les offres déjà reçues ont été conservées."
        )
    return payload


class JobSpyConnector(BaseJobConnector):
    # Le résultat plafonné ne peut pas démontrer qu'une annonce est retirée.
    exhaustive = False

    def __init__(self, site, run_id=None):
        if site not in SITES:
            raise ConnectorError("Site JobSpy inconnu.")
        self.site = site
        self.run_id = run_id
        self.warnings = []

    async def _search(self, scope, title, offset, hours_old):
        args = {
            "city": scope.home.get("city") or scope.home.get("postal_code"),
            "radius": scope.radius_km,
            "site": self.site,
            "title": title,
            "offset": offset,
            "hours_old": hours_old,
        }
        process = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-m", "backend.connectors.jobspy_connector"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding="utf-8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        communication = asyncio.create_task(asyncio.to_thread(process.communicate, json.dumps(args)))
        try:
            async with asyncio.timeout(120):
                stdout, _ = await asyncio.shield(communication)
            payload = json.loads(stdout.splitlines()[-1])
        except TimeoutError:
            raise ConnectorError(
                f"{self.site} ne répond pas dans le délai de 120 secondes."
            ) from None
        except (ValueError, IndexError):
            raise ConnectorError(
                f"Collecte {self.site} interrompue. Vérifiez le module python-jobspy."
            ) from None
        finally:
            if process.poll() is None:
                process.kill()
            await communication
        if payload.get("error"):
            raise ConnectorError(payload["error"])
        if payload.get("warning"):
            self.warnings.append(payload["warning"])
        return payload["rows"]

    async def collect(self, scope):
        return await self.collect_stream(scope, None)

    async def collect_stream(self, scope, emit):
        journal = getattr(self, "journal", None) or ScanJournal.for_search(
            scope, self.site, self.run_id
        )
        event = f"Scanner {self.site} · n° {journal.run}"
        if journal.paused():
            raise ConnectorError(f"{self.site} en pause selon Retry-After.")
        for index, target in enumerate(scope.targets):
            if index:
                await asyncio.sleep(2)
            try:
                await self.discover(scope, target, journal, event)
            except ConnectorError as exc:
                self.warnings.append(str(exc))
                record(event, f"{target['title']} · {exc}", "avertissement")
        checked = []
        async with httpx.AsyncClient(timeout=10) as client:
            for offer in journal.pending():
                offer.location_city = offer.location_city.split(",")[0].strip()
                journal.attempted(offer)
                try:
                    state = await listing_state(client, offer)
                except ListingBlocked as exc:
                    self.warnings.append(str(exc))
                    journal.defer(exc.retry_after)
                    break
                except (httpx.HTTPError, ValueError):
                    continue
                if state == "confirmée":
                    if emit:
                        emit([offer])
                    else:
                        checked.append(offer)
                elif state != "à vérifier":
                    with connect() as db:
                        journal.mark(db, offer, state)
        return checked

    async def discover(self, scope, target, journal, event):
        tid = target["id"]
        cursor, completed, _ = journal.page(tid)
        started = cursor.get("started", time.time())
        since = cursor.get("since", completed)
        offset = cursor.get("offset", 0)
        previous = cursor.get("fingerprint")
        for page_index in range(3):
            if page_index:
                await asyncio.sleep(2)
            hours = (
                max(24, math.ceil((time.time() - since) / 3600) + 24) if since else None
            )
            before = len(self.warnings)
            found = await self._search(scope, target["title"], offset, hours)
            cards = [card for row in found if (card := self.normalize(row, tid))]
            fingerprint = hashlib.sha256(
                json.dumps(sorted(c.external_id for c in cards)).encode()
            ).hexdigest()
            partial = len(self.warnings) > before
            full = len(found) >= RESULT_LIMIT
            stalled = full and fingerprint == previous
            complete = not full and not partial
            next_offset = offset if partial or stalled else offset + len(found)
            checkpoint = (
                {}
                if complete
                else {
                    "offset": next_offset,
                    "since": since,
                    "fingerprint": previous if partial else fingerprint,
                    "started": started,
                }
            )
            journal.save_page(
                tid, cards, checkpoint, complete=complete, watermark=started
            )
            if complete:
                reason = "fin des résultats"
            elif stalled or partial:
                reason = "page répétée" if stalled else "réponse partielle"
            else:
                reason = "suite enregistrée"
            message = f"{target['title']} · position {offset} · {len(cards)} références · {reason}."
            record(event, message)
            if complete:
                return
            if partial or stalled or page_index == 2:
                self.warnings.append(message)
                return
            offset, previous = next_offset, fingerprint

    def normalize(self, row, target_id):
        url = row.get("job_url") or row.get("job_url_direct")
        if not url or not row.get("title"):
            return None
        external = str(row.get("id") or hashlib.sha256(url.encode()).hexdigest())
        return NormalizedOffer(
            source_name=self.site,
            search_target_id=target_id,
            search_target_ids=[target_id] if target_id is not None else [],
            external_id=external,
            url=url,
            title=row["title"],
            company_name=row.get("company") or "",
            location_city=row.get("location") or "",
            contract_type=str(row.get("job_type") or ""),
            published_at=row.get("date_posted"),
            remote_policy="remote" if row.get("is_remote") else "",
            salary_min=row.get("min_amount"),
            salary_max=row.get("max_amount"),
            salary_raw=" ".join(
                str(row[k])
                for k in ("min_amount", "max_amount", "currency", "interval")
                if row.get(k)
            ),
            description_full=row.get("description") or "",
        )


if __name__ == "__main__":
    try:
        answer = worker(json.loads(sys.stdin.read()))
    except Exception:
        answer = {
            "error": "Site indisponible ou non pris en charge par cette version de python-jobspy."
        }
    print(json.dumps(answer, ensure_ascii=True))
