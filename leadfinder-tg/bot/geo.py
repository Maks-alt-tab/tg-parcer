"""Поиск организаций: геокодер, Overpass API и скоринг лидов.

Логика один в один перенесена из браузерной версии LeadFinder, чтобы результаты
в Telegram-приложении совпадали с результатами в браузере.
"""
from __future__ import annotations

import asyncio
import math
from urllib.parse import urlparse

import aiohttp

MAX_LEADS = 800

BEAUTY = ("hairdresser", "beauty", "massage", "tattoo", "nail_salon")
CAFE = ("cafe", "fast_food", "ice_cream", "food_court")
AUTO = ("car_repair", "car_wash", "tyres", "car_parts")
MED = ("dentist", "clinic", "doctors", "veterinary")
SHOP_RE = (
    "^(convenience|clothes|florist|butcher|greengrocer|shoes|books|gift|pet|jewelry|hardware|"
    "cosmetics|deli|toys|fabric|stationery|houseware|bag|optician|mobile_phone|electronics|"
    "furniture|bicycle|beverages|confectionery|dairy|seafood|cheese|wine|second_hand|"
    "variety_store|general)$"
)
SHOP_SET = frozenset(SHOP_RE.strip("^$()").split("|"))

SPHERES: dict[str, dict] = {
    "beauty": {
        "label": "Салоны красоты",
        "parts": [
            'nwr["shop"~"^(hairdresser|beauty|massage|tattoo|nail_salon)$"]',
            'nwr["leisure"="spa"]',
        ],
        "match": lambda t: t.get("shop") in BEAUTY or t.get("leisure") == "spa",
    },
    "cafe": {
        "label": "Кафе и пекарни",
        "parts": [
            'nwr["amenity"~"^(cafe|fast_food|ice_cream|food_court)$"]',
            'nwr["shop"="bakery"]',
        ],
        "match": lambda t: t.get("amenity") in CAFE or t.get("shop") == "bakery",
    },
    "shop": {
        "label": "Небольшие магазины",
        "parts": [f'nwr["shop"~"{SHOP_RE}"]'],
        "match": lambda t: (
            t.get("shop") in SHOP_SET
            and t.get("shop") not in BEAUTY
            and t.get("shop") not in AUTO
            and t.get("shop") != "bakery"
        ),
    },
    "auto": {
        "label": "Автосервисы",
        "parts": [
            'nwr["shop"~"^(car_repair|car_wash|tyres|car_parts)$"]',
            'nwr["amenity"="car_wash"]',
        ],
        "match": lambda t: t.get("shop") in AUTO or t.get("amenity") == "car_wash",
    },
    "fitness": {
        "label": "Фитнес и спорт",
        "parts": ['nwr["leisure"~"^(fitness_centre|sports_centre)$"]'],
        "match": lambda t: t.get("leisure") in ("fitness_centre", "sports_centre"),
    },
    "medical": {
        "label": "Клиники и стоматологии",
        "parts": [
            'nwr["amenity"~"^(dentist|clinic|doctors|veterinary)$"]',
            'nwr["healthcare"~"^(dentist|clinic|doctor)$"]',
        ],
        "match": lambda t: t.get("amenity") in MED
        or t.get("healthcare") in ("dentist", "clinic", "doctor"),
    },
}


class GeoError(Exception):
    """Понятная пользователю ошибка поиска."""


def clamp(value: float, low: float, high: float) -> float:
    return min(high, max(low, value))


def fmt_km(meters: float) -> str:
    km = meters / 1000.0
    text = str(round(km)) if km >= 10 else f"{km:.1f}".replace(".", ",")
    return f"{text} км"


def pick(tags: dict, keys: tuple[str, ...]) -> str:
    for key in keys:
        value = tags.get(key)
        if value and str(value).strip():
            return str(value).strip()
    return ""


def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371000.0
    rad = math.radians
    d_lat = rad(lat2 - lat1)
    d_lon = rad(lon2 - lon1)
    a = (
        math.sin(d_lat / 2) ** 2
        + math.cos(rad(lat1)) * math.cos(rad(lat2)) * math.sin(d_lon / 2) ** 2
    )
    return 2 * radius * math.asin(math.sqrt(a))


def build_query(spheres: list[str], lat: float, lon: float, radius_m: float) -> str:
    around = f"(around:{int(round(radius_m))},{lat:.6f},{lon:.6f})"
    parts: list[str] = []
    for key in spheres:
        for part in SPHERES[key]["parts"]:
            parts.append(part + around + ";")
    body = "\n  ".join(parts)
    return f"[out:json][timeout:90];\n(\n  {body}\n);\nout center {MAX_LEADS};"


def process_elements(
    elements: list[dict],
    spheres: list[str],
    city_name: str,
    place: dict,
    radius_m: float,
    only_no_site: bool,
) -> list[dict]:
    seen: set[str] = set()
    out: list[dict] = []

    for el in elements:
        tags = el.get("tags") or {}
        if tags.get("disused") or tags.get("abandoned"):
            continue
        if tags.get("shop") in ("vacant", "no"):
            continue

        key = f"{el.get('type')}/{el.get('id')}"
        if key in seen:
            continue

        name = str(tags.get("name") or tags.get("brand") or tags.get("operator") or "").strip()
        if not name:
            continue

        center = el.get("center") or {}
        lat = el.get("lat", center.get("lat"))
        lon = el.get("lon", center.get("lon"))
        if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
            continue

        website = pick(tags, ("website", "contact:website", "url", "contact:url"))
        if only_no_site and website:
            continue

        sphere_key = next((k for k in spheres if SPHERES[k]["match"](tags)), spheres[0])
        phone = pick(tags, ("phone", "contact:phone", "contact:mobile", "mobile"))
        street = str(tags.get("addr:street") or "")
        house = str(tags.get("addr:housenumber") or "")
        address = " ".join(x for x in (street, house) if x) or str(tags.get("addr:full") or "")
        city = str(tags.get("addr:city") or city_name)
        hours = str(tags.get("opening_hours") or "")
        is_chain = bool(tags.get("brand") or tags.get("brand:wikidata") or tags.get("brand:wikipedia"))
        dist = haversine(place["lat"], place["lon"], lat, lon)

        score = 20
        if not website:
            score += 35
        if phone:
            score += 15
        if street and house:
            score += 10
        elif street:
            score += 4
        if hours:
            score += 5
        score += 5  # осмысленное название
        if not is_chain:
            score += 5
        if dist <= radius_m * 0.5:
            score += 5
        score = int(min(100, score))

        priority = "A" if score >= 80 else "B" if score >= 60 else "C"

        seen.add(key)
        out.append(
            {
                "id": key,
                "osmId": el.get("id"),
                "osmType": el.get("type"),
                "name": name,
                "sphereKey": sphere_key,
                "sphereLabel": SPHERES[sphere_key]["label"],
                "city": city,
                "phone": phone,
                "website": website,
                "address": address,
                "hours": hours,
                "lat": lat,
                "lon": lon,
                "dist": round(dist, 1),
                "distanceText": fmt_km(dist) + " от центра",
                "score": score,
                "priority": priority,
                "osmUrl": f"https://www.openstreetmap.org/{el.get('type')}/{el.get('id')}",
            }
        )

    out.sort(key=lambda lead: (-lead["score"], lead["name"]))
    return out[:MAX_LEADS]


# ----------------------------------------------------------------------------
# Сеть
# ----------------------------------------------------------------------------
async def geocode(session: aiohttp.ClientSession, settings, query: str) -> dict:
    params = {
        "format": "jsonv2",
        "limit": "1",
        "extratags": "1",
        "accept-language": "ru",
        "q": query,
    }
    try:
        async with session.get(
            settings.nominatim_url,
            params=params,
            timeout=aiohttp.ClientTimeout(total=25),
        ) as resp:
            if resp.status != 200:
                raise GeoError(f"Геокодер недоступен (код {resp.status})")
            data = await resp.json(content_type=None)
    except GeoError:
        raise
    except (asyncio.TimeoutError, aiohttp.ClientError, ValueError) as exc:
        raise GeoError("Геокодер не отвечает — попробуйте ещё раз чуть позже") from exc

    if not data:
        raise GeoError(f"Город «{query}» не найден")
    item = data[0]
    lat, lon = float(item["lat"]), float(item["lon"])

    auto_radius = 6000.0
    bbox = item.get("boundingbox")
    if isinstance(bbox, list) and len(bbox) == 4:
        south, north, west, east = (float(x) for x in bbox)
        height = (north - south) * 111320
        width = (east - west) * 111320 * math.cos(math.radians((south + north) / 2))
        auto_radius = float(clamp(round(math.hypot(height, width) * 0.35), 3000, 25000))

    return {
        "lat": lat,
        "lon": lon,
        "displayName": item.get("display_name") or query,
        "autoRadius": auto_radius,
    }


async def fetch_overpass(
    session: aiohttp.ClientSession, settings, query: str
) -> tuple[list[dict], list[str]]:
    """Возвращает (elements, предупреждения). Перебирает зеркала по очереди."""
    warnings: list[str] = []
    for url in settings.overpass_urls:
        host = urlparse(url).netloc or url
        try:
            async with session.post(
                url,
                data={"data": query},
                timeout=aiohttp.ClientTimeout(total=settings.search_timeout),
            ) as resp:
                if resp.status != 200:
                    raise GeoError(f"Overpass ответил {resp.status}")
                data = await resp.json(content_type=None)
            elements = data.get("elements")
            if not isinstance(elements, list):
                raise GeoError("Некорректный ответ Overpass")
            return elements, warnings
        except GeoError:
            warnings.append(f"Сервер {host} недоступен, пробую следующий…")
        except asyncio.TimeoutError:
            warnings.append(f"Сервер {host} не ответил вовремя, пробую следующий…")
        except (aiohttp.ClientError, ValueError):
            warnings.append(f"Сервер {host} недоступен, пробую следующий…")

    raise GeoError("Все серверы Overpass недоступны. Попробуйте позже.")
