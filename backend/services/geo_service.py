import json
import math

import httpx

from backend.connectors.base import ConnectorError
from backend.database.db import connect, setting


def haversine(lat1, lon1, lat2, lon2, *, rounded=True):
    if any(v is None for v in (lat1, lon1, lat2, lon2)):
        return None
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(dlon / 2) ** 2
    )
    distance = 12742 * math.asin(min(1, math.sqrt(a)))
    return round(distance, 2) if rounded else distance


def read_cache(key):
    with connect() as db:
        row = db.execute(
            "SELECT payload_json FROM geo_cache WHERE cache_key=?", (key,)
        ).fetchone()
    return json.loads(row[0]) if row else None


def write_cache(key, kind, value):
    with connect() as db:
        db.execute(
            """INSERT OR REPLACE INTO geo_cache(cache_key,kind,payload_json,updated_at)
                   VALUES (?,?,?,CURRENT_TIMESTAMP)""",
            (key, kind, json.dumps(value, ensure_ascii=False)),
        )


async def autocomplete(query, municipality=False):
    key = f"geo:{int(municipality)}:{query.strip().casefold()}"
    cached = read_cache(key)
    if cached is not None:
        return cached
    params = {"q": query, "limit": 5}
    if municipality:
        params["type"] = "municipality"
    async with httpx.AsyncClient(timeout=7, follow_redirects=True) as client:
        for url in (
            "https://data.geopf.fr/geocodage/search",
            "https://api-adresse.data.gouv.fr/search/",
        ):
            try:
                response = await client.get(url, params=params)
                response.raise_for_status()
                results = []
                for item in response.json()["features"]:
                    prop = item["properties"]
                    lon, lat = item["geometry"]["coordinates"][:2]
                    results.append(
                        dict(
                            lat=lat,
                            lon=lon,
                            address=prop.get("label"),
                            city=prop.get("city") or prop.get("name"),
                            postal_code=prop.get("postcode"),
                            insee_code=prop.get("citycode"),
                        )
                    )
                write_cache(key, "geocode", results)
                return results
            except (httpx.HTTPError, KeyError, ValueError):
                continue
    raise ConnectorError("Le service d'adresse ne répond pas. Réessayez plus tard.")


async def postal_municipality(city, postal):
    """Vérifie les communes multi-codes postaux sur le découpage administratif."""
    from .deduplicator import normalize
    if not city or not postal.isdigit() or len(postal) != 5:
        return None
    key = f"commune:{postal}:{normalize(city)}"
    cached = read_cache(key)
    if cached is not None:
        return tuple(cached) if cached else None
    try:
        async with httpx.AsyncClient(timeout=6) as client:
            response = await client.get("https://geo.api.gouv.fr/communes",
                params={"codePostal":postal,"fields":"nom,centre,codesPostaux"})
            response.raise_for_status()
            matches = [r["centre"]["coordinates"] for r in response.json()
                       if normalize(r["nom"])==normalize(city) and postal in r["codesPostaux"]]
        result = list(reversed(matches[0])) if len(matches)==1 else []
        write_cache(key,"geocode",result)
        return tuple(result) if result else None
    except (httpx.HTTPError,ValueError,TypeError,KeyError):
        return None


async def route_minutes(home, lat, lon):
    if None in (home.get("lat"), home.get("lon"), lat, lon):
        return None
    config = setting("routing_config")
    ors = config.get("provider") == "openrouteservice"
    coords = [f"{home['lon']:.5f},{home['lat']:.5f}", f"{lon:.5f},{lat:.5f}"]
    key = "route:" + ("ors" if ors else "osrm") + ":" + ";".join(coords)
    cached = read_cache(key)
    if cached is not None:
        return cached
    try:
        async with httpx.AsyncClient(timeout=7) as client:
            if ors:
                if not config.get("ors_api_key"):
                    return None
                result = await client.get(
                    "https://api.openrouteservice.org/v2/directions/driving-car",
                    params={"start": coords[0], "end": coords[1]},
                    headers={"Authorization": config["ors_api_key"]},
                )
                result.raise_for_status()
                seconds = result.json()["features"][0]["properties"]["summary"][
                    "duration"
                ]
            else:
                result = await client.get(
                    "https://router.project-osrm.org/route/v1/driving/"
                    + ";".join(coords),
                    params={"overview": "false"},
                )
                result.raise_for_status()
                seconds = result.json()["routes"][0]["duration"]
        minutes = round(seconds / 60)
        write_cache(key, "route", minutes)
        return minutes
    except (httpx.HTTPError, KeyError, IndexError, ValueError):
        return None
