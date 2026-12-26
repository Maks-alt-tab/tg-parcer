"""Тесты поисковой логики (порт из браузерной версии)."""
from bot.geo import (
    SPHERES,
    build_query,
    clamp,
    fmt_km,
    haversine,
    process_elements,
)

CENTER = {"lat": 55.796127, "lon": 49.106405}


def el(node_id, tags, lat=55.798, lon=49.108, etype="node", center=None):
    item = {"type": etype, "id": node_id, "tags": tags}
    if center is not None:
        item["center"] = center
    else:
        item["lat"], item["lon"] = lat, lon
    return item


ELEMENTS = [
    el(1, {"shop": "hairdresser", "name": "Салон «Волна»", "phone": "+7 843 111-22-33",
           "addr:street": "ул. Баумана", "addr:housenumber": "10", "opening_hours": "Mo-Su 09:00-21:00"}),
    el(2, {"shop": "hairdresser", "name": "Сеть Красоты", "brand": "Красота", "website": "https://example.com"}),
    el(3, {"amenity": "cafe", "name": "Кафе Уют", "addr:street": "ул. Пушкина"}),
    el(4, {"shop": "convenience", "name": "Магазин у дома", "phone": "8-800-555-35-35",
           "addr:street": "ул. Мира", "addr:housenumber": "5"}, lat=55.7961, lon=49.1064),
    el(5, {"shop": "hairdresser"}),                          # без названия
    el(6, {"shop": "vacant", "name": "Пустое помещение"}),   # заброшено
    el(7, {"amenity": "cafe", "name": "Дубль", "website": "x.ru"}),
    el(8, {"shop": "bakery", "name": "Пекарня «Хлеб»", "contact:phone": "+7 900 000-00-00",
           "contact:website": "pekar.ru"}, etype="way", center={"lat": 55.82, "lon": 49.13}),
]


def run(only_no_site=True, spheres=("beauty", "cafe", "shop")):
    return process_elements(list(ELEMENTS), list(spheres), "Казань", CENTER, 6000, only_no_site)


def test_only_no_site_filters_and_scoring():
    leads = run(only_no_site=True)
    names = [x["name"] for x in leads]
    assert names == ["Салон «Волна»", "Магазин у дома", "Кафе Уют"]
    top = leads[0]
    assert (top["score"], top["priority"]) == (100, "A")
    assert top["sphereLabel"] == "Салоны красоты"
    assert top["address"] == "ул. Баумана 10"
    assert top["distanceText"].endswith("от центра")
    assert top["osmUrl"] == "https://www.openstreetmap.org/node/1"
    assert leads[1]["priority"] == "A"          # 95
    assert leads[2]["priority"] == "B"          # 74


def test_spheres_detected():
    leads = run(only_no_site=False)
    by_name = {x["name"]: x for x in leads}
    assert by_name["Кафе Уют"]["sphereKey"] == "cafe"
    assert by_name["Магазин у дома"]["sphereKey"] == "shop"
    assert by_name["Пекарня «Хлеб»"]["sphereKey"] == "cafe"
    assert all(x["priority"] in {"A", "B", "C"} for x in leads)


def test_way_center_and_website_leads():
    leads = run(only_no_site=False)
    assert len(leads) == 6
    bakery = next(x for x in leads if x["name"] == "Пекарня «Хлеб»")
    assert bakery["address"] == ""
    assert bakery["phone"] == "+7 900 000-00-00"


def test_build_query_contains_all_parts():
    q = build_query(["beauty", "cafe"], 55.796127, 49.106405, 6000)
    assert "[out:json][timeout:90];" in q
    assert q.count("(around:6000,55.796127,49.106405)") == 4  # beauty: 2 части + cafe: 2 части
    assert 'nwr["shop"="bakery"]' in q
    assert q.strip().endswith("out center 800;")


def test_helpers():
    assert fmt_km(3400) == "3,4 км"
    assert fmt_km(12000) == "12 км"
    assert clamp(1000, 3000, 25000) == 3000
    assert clamp(99999, 3000, 25000) == 25000
    # расстояние Казань-центр → точка 55.82, 49.13 ≈ 2.9 км
    d = haversine(CENTER["lat"], CENTER["lon"], 55.82, 49.13)
    assert 2800 < d < 3100


def test_all_spheres_have_match_and_parts():
    for key, sphere in SPHERES.items():
        assert sphere["label"] and sphere["parts"]
        assert callable(sphere["match"])
