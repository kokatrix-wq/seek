import asyncio
import re
from urllib.parse import quote

import httpx

from backend.database.db import setting

from .base import BaseJobConnector, ConnectorError, NormalizedOffer, SearchScope

TOKEN_URL = "https://entreprise.francetravail.fr/connexion/oauth2/access_token"
OFFERS_URL = "https://api.francetravail.io/partenaire/offresdemploi/v2/offres"


class FranceTravailConnector(BaseJobConnector):
    def __init__(self):
        self._token = ""

    async def token(self):
        config = setting("france_travail_config")
        if not config.get("client_id") or not config.get("client_secret"):
            raise ConnectorError(
                "Renseignez vos identifiants France Travail dans les paramètres."
            )
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(
                TOKEN_URL,
                params={"realm": "/partenaire"},
                data={
                    "grant_type": "client_credentials",
                    "scope": "api_offresdemploiv2 o2dsoffre",
                    "client_id": config["client_id"],
                    "client_secret": config["client_secret"],
                },
            )
        if response.is_error:
            try:
                details = response.json()
            except ValueError:
                details = {}
            if isinstance(details, dict) and details.get("error") == "invalid_client":
                raise ConnectorError(
                    f"France Travail refuse ces identifiants (HTTP {response.status_code}, invalid_client). "
                    "Vérifiez le Client ID, le secret et l’accès de votre application à l’API Offres d’emploi."
                )
            raise ConnectorError(
                f"Authentification France Travail refusée (HTTP {response.status_code})."
            )
        token = response.json().get("access_token")
        if not token:
            raise ConnectorError("France Travail n’a pas fourni de jeton d’accès.")
        self._token = token
        return token

    async def request(self, client, url, params=None):
        for attempt in range(3):
            await asyncio.sleep(0.2)
            result = await client.get(
                url, params=params, headers={"Authorization": "Bearer " + self._token}
            )
            if result.status_code != 429:
                return result
            delay = result.headers.get("Retry-After", "")
            if attempt < 2:
                await asyncio.sleep(
                    min(15, int(delay)) if delay.isdigit() else 2**attempt
                )
        raise ConnectorError("Quota France Travail dépassé. Réessayez plus tard.")

    async def collect(self, scope: SearchScope):
        await self.token()
        commune = scope.home.get("insee_code")
        if not commune:
            raise ConnectorError(
                "Sélectionnez une adresse avec son code INSEE dans les paramètres."
            )
        results = {}
        async with httpx.AsyncClient(timeout=30) as client:
            for target in scope.targets:
                params = {"commune": commune, "distance": scope.radius_km}
                if target.get("rome_code"):
                    params["codeROME"] = target["rome_code"]
                else:
                    params["motsCles"] = target["title"]
                for start in range(0, 3150, 150):
                    if start >= 3000:
                        raise ConnectorError(
                            "Recherche France Travail trop large. Réduisez le rayon."
                        )
                    params["range"] = f"{start}-{start + 149}"
                    response = await self.request(
                        client, OFFERS_URL + "/search", params
                    )
                    if response.status_code == 204:
                        break
                    if response.status_code not in (200, 206):
                        raise ConnectorError(
                            f"Recherche France Travail interrompue (HTTP {response.status_code})."
                        )
                    rows = response.json()["resultats"]
                    for row in rows:
                        offer = self.normalize(row)
                        offer.search_target_id = target.get("id")
                        results[offer.external_id] = offer
                    total = response.headers.get("Content-Range", "").split("/")[-1]
                    if (
                        len(rows) < 150
                        or total.isdigit()
                        and start + len(rows) >= int(total)
                    ):
                        break
        return list(results.values())

    @staticmethod
    def normalize(row):
        place = row.get("lieuTravail") or {}
        salary = (row.get("salaire") or {}).get("libelle", "")
        # L'API encode la période et les montants dans le libellé, parfois suivi de « sur 12 mois ».
        amount_text = (
            re.split(r"\bsur\s+\d+\s+mois", salary, flags=re.IGNORECASE)[0]
            .replace("\xa0", " ")
            .replace("\u202f", " ")
        )
        amounts = re.findall(
            r"(?<!\d)\d{1,3}(?: \d{3})+(?:[,.]\d+)?|\d+(?:[,.]\d+)?", amount_text
        )
        amounts = [
            float(value.replace(" ", "").replace(",", ".")) for value in amounts[:2]
        ]
        return NormalizedOffer(
            source_name="france_travail",
            external_id=row["id"],
            title=row["intitule"],
            description_full=row.get("description", ""),
            company_name=(row.get("entreprise") or {}).get("nom", ""),
            contract_type=row.get("typeContrat", ""),
            working_time=row.get("dureeTravailLibelle", ""),
            salary_raw=salary,
            salary_min=min(amounts, default=None),
            salary_max=max(amounts, default=None),
            published_at=row.get("dateCreation"),
            rome_code=row.get("romeCode", ""),
            insee_code=place.get("commune", ""),
            postal_code=place.get("codePostal", ""),
            location_city=re.sub(r"^\d+[A-Z]?\s*-\s*", "", place.get("libelle", "")),
            lat=place.get("latitude"),
            lon=place.get("longitude"),
            url=(row.get("origineOffre") or {}).get("urlOrigine")
            or "https://candidat.francetravail.fr/offres/recherche/detail/"
            + quote(row["id"], safe=""),
        )

    async def check_offer_alive(self, external_id):
        if not self._token:
            await self.token()
        async with httpx.AsyncClient(timeout=20) as client:
            response = await self.request(
                client, OFFERS_URL + "/" + quote(external_id, safe="")
            )
        if response.status_code in (204, 404):
            return False
        if response.status_code == 200:
            return True
        raise ConnectorError(
            f"Vérification France Travail indisponible (HTTP {response.status_code})."
        )
