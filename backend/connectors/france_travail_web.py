import re
from dataclasses import asdict

from backend.services.activity_log import record

from .base import BaseJobConnector, ConnectorError, NormalizedOffer
from .france_travail_web_process import run_worker


class FranceTravailWebConnector(BaseJobConnector):
    exhaustive = False

    def __init__(
        self, freshness_days=14, max_details=80, *, max_offers_per_target=25, timeout=180
    ):
        if freshness_days not in (3, 7, 14, 31):
            raise ConnectorError("France Travail (Web) accepte une fraîcheur de 3, 7, 14 ou 31 jours.")
        if max_details < 0 or max_offers_per_target < 1 or timeout <= 0:
            raise ConnectorError("Les limites France Travail (Web) sont invalides.")
        self.freshness_days = freshness_days
        self.max_details = max_details
        self.max_offers_per_target = max_offers_per_target
        self.timeout = timeout
        self.warnings = []

    async def collect(self, scope):
        return await self.collect_stream(scope, None)

    async def collect_stream(self, scope, emit):
        self.warnings = []
        if not scope.targets:
            return []
        commune = str(scope.home.get("insee_code") or "").upper()
        if not re.fullmatch(r"(?:\d{2}|2[AB])\d{3}", commune):
            raise ConnectorError(
                "Sélectionnez une commune de domicile avec un code INSEE dans les paramètres."
            )
        request = {
            "scope": asdict(scope),
            "freshness_days": self.freshness_days,
            "max_details": self.max_details,
            "max_offers_per_target": self.max_offers_per_target,
        }
        request["scope"]["home"]["insee_code"] = commune
        if journal := getattr(self, "journal", None):
            if journal.paused():
                raise ConnectorError("France Travail Web en pause selon Retry-After.")
            request["journal"] = vars(journal)
        offers = []
        def receive(events):
            batch = []
            for event in events:
                if "offer" in event:
                    batch.append(NormalizedOffer.model_validate(event["offer"]))
                elif "retry_after" in event:
                    if journal:
                        journal.defer(event["retry_after"])
                elif "progress" in event:
                    record(f"Scanner France Travail Web · n° {journal.run}", event["progress"])
                else:
                    self.warnings.append(event["warning"])
            if batch and emit:
                emit(batch)
            else:
                offers.extend(batch)
        if emit:
            receive(await run_worker(request,self.timeout,receive))
        else:
            receive(await run_worker(request,self.timeout))
        return offers
