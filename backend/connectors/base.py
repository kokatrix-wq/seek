from abc import ABC, abstractmethod
from dataclasses import dataclass

from pydantic import BaseModel, Field


class NormalizedOffer(BaseModel):
    search_target_id: int | None = None
    search_target_ids: list[int] = Field(default_factory=list)
    source_name: str
    external_id: str = Field(min_length=1)
    url: str = ""
    title: str = Field(min_length=1)
    company_name: str = ""
    contract_type: str = ""
    working_time: str = ""
    remote_policy: str = ""
    salary_min: float | None = None
    salary_max: float | None = None
    salary_raw: str = ""
    location_city: str = ""
    postal_code: str = ""
    insee_code: str = ""
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    description_full: str = ""
    rome_code: str = ""
    published_at: str | None = None


@dataclass
class SearchScope:
    home: dict
    radius_km: int
    targets: list[dict]


class ConnectorError(Exception):
    """Diagnostic présentable sans révéler les secrets du fournisseur."""


class BaseJobConnector(ABC):
    exhaustive = True

    @abstractmethod
    async def collect(self, scope: SearchScope) -> list[NormalizedOffer]:
        pass

    async def check_offer_alive(self, external_id: str) -> bool | None:
        return None
