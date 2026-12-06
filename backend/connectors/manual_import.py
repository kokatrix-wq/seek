import asyncio
import hashlib
import ipaddress
import re
import socket
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup
from pydantic import BaseModel, Field

from backend.database.db import setting
from backend.services.ft_identity import canonical_id

from .base import BaseJobConnector, ConnectorError, NormalizedOffer


class ImportRequest(BaseModel):
    text: str = Field("", max_length=400_000)
    url: str = Field("", max_length=4096)
    title: str = Field("", max_length=500)
    company_name: str = Field("", max_length=500)
    location_city: str = Field("", max_length=500)
    contract_type: str = Field("", max_length=100)
    postal_code: str = Field("", max_length=20)


async def public_address(url):
    try:
        parts = urlsplit(url)
        if (
            parts.scheme not in {"https", "http"}
            or not parts.hostname
            or parts.username
            or parts.password
        ):
            raise ValueError
        port = parts.port or (443 if parts.scheme == "https" else 80)
        if port not in {80, 443}:
            raise ValueError
        records = await asyncio.to_thread(
            socket.getaddrinfo, parts.hostname, port, type=socket.SOCK_STREAM
        )
        addresses = [ipaddress.ip_address(record[4][0]) for record in records]
        if not addresses or any(
            not ip.is_global or ip.is_multicast for ip in addresses
        ):
            raise ValueError
    except (ValueError, OSError):
        raise ConnectorError(
            "Adresse publique HTTP(S) inaccessible ou non autorisée."
        ) from None
    return parts, addresses[0]


async def download_page(url):
    async with httpx.AsyncClient(timeout=12, trust_env=False) as client:
        for _ in range(5):
            parts, address = await public_address(url)
            pinned = httpx.URL(url).copy_with(host=str(address))
            async with client.stream(
                "GET",
                pinned,
                headers={"Host": parts.netloc},
                extensions={"sni_hostname": parts.hostname.encode("idna").decode()},
            ) as response:
                if response.is_redirect:
                    url = urljoin(url, response.headers.get("location", ""))
                    continue
                if response.is_error:
                    raise ConnectorError(
                        f"Page inaccessible (HTTP {response.status_code}). Collez son texte."
                    )
                if not any(
                    t in response.headers.get("content-type", "")
                    for t in ("html", "text/plain")
                ):
                    raise ConnectorError(
                        "Cette URL ne contient pas une annonce en texte ou HTML."
                    )
                body = bytearray()
                async for chunk in response.aiter_bytes(65536):
                    body.extend(chunk)
                    if len(body) > 4_000_000:
                        raise ConnectorError(
                            "La page dépasse 4 Mo. Collez le texte de l'annonce."
                        )
                soup = BeautifulSoup(bytes(body), "html.parser")
                title = soup.title.get_text(strip=True) if soup.title else ""
                try:
                    import trafilatura

                    text = trafilatura.extract(str(soup), include_links=False)
                except ImportError:
                    text = None
                if not text:
                    for element in soup(["script", "style", "nav", "footer"]):
                        element.decompose()
                    text = (soup.find("main") or soup).get_text("\n", strip=True)
                return title, text[:400_000]
    raise ConnectorError("Trop de redirections. Collez le texte de l'annonce.")


class ManualImportConnector(BaseJobConnector):
    exhaustive = False

    def __init__(self, request, mode):
        self.request = request
        self.mode = mode

    async def collect(self, scope=None):
        data = self.request.model_dump()
        if data["url"] and (
            urlsplit(data["url"]).scheme not in {"http", "https"}
            or not urlsplit(data["url"]).hostname
        ):
            raise ConnectorError("Indiquez une URL HTTP(S) valide.")
        if self.mode == "url":
            data["title"], data["text"] = await download_page(data["url"])
        text = data.pop("text").strip()
        if not text:
            raise ConnectorError("Collez le texte complet de l'annonce.")
        config = setting("llm_config")
        fields = {}
        if config.get("model"):
            from fastapi import HTTPException

            from backend.services.llm_client import LLMClient

            try:
                editable = NormalizedOffer.model_json_schema()["properties"]
                for key in ("source_name", "external_id", "url", "description_full"):
                    editable.pop(key)
                fields = await LLMClient().generate_json(
                    "offer_extract", {"text": text[:70_000], "champs": editable}
                )
            except HTTPException:
                raise
            except Exception:
                raise ConnectorError(
                    "Extraction par l'IA interrompue. Vérifiez le fournisseur dans les paramètres."
                ) from None
        # Identité, URL et texte complet restent déterminés par le document reçu.
        allowed = {
            "title",
            "company_name",
            "location_city",
            "postal_code",
            "insee_code",
            "rome_code",
            "contract_type",
            "working_time",
            "salary_min",
            "salary_max",
            "salary_raw",
            "remote_policy",
        }
        values = {k: v for k, v in fields.items() if k in allowed and v is not None}
        values.update({k: v for k, v in data.items() if v})
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        values.setdefault("title", lines[0][:300])
        for key, labels in {
            "company_name": "entreprise|société|employeur",
            "location_city": "ville|lieu|localisation",
            "contract_type": "contrat|type de contrat",
        }.items():
            match = re.search(
                rf"^(?:{labels})\s*:\s*(.+)$", text, re.IGNORECASE | re.MULTILINE
            )
            if match:
                values.setdefault(key, match[1].strip()[:300])
        identity = data["url"] or text
        return [
            NormalizedOffer(
                **values,
                description_full=text,
                source_name="extension" if self.mode == "extension" else "manual",
                external_id=canonical_id(data["url"])
                or hashlib.sha256(identity.encode()).hexdigest(),
            )
        ]
