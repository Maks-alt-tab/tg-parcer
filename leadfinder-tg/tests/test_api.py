"""Интеграционные тесты HTTP API (без реального Telegram и без сети)."""
import asyncio
import json
import time
from dataclasses import replace

from aiohttp.test_utils import TestClient, TestServer

from bot import web as webmod
from bot.auth import make_init_data
from bot.config import Settings
from bot.geo import GeoError
from bot.storage import Storage
from bot.web import create_app

TOKEN = "123456:TEST-TOKEN"

FAKE_ELEMENTS = [
    {"type": "node", "id": 11, "lat": 55.798, "lon": 49.108,
     "tags": {"shop": "hairdresser", "name": "Салон «Волна»", "phone": "+7 843 111-22-33",
              "addr:street": "ул. Баумана", "addr:housenumber": "10"}},
    {"type": "node", "id": 12, "lat": 55.80, "lon": 49.11,
     "tags": {"amenity": "cafe", "name": "Кафе Уют"}},
    {"type": "node", "id": 13, "lat": 55.80, "lon": 49.11,
     "tags": {"shop": "clothes", "name": "Магазин Одежда", "website": "https://example.com"}},
]


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_document(self, chat_id, document, caption=None, **kwargs):
        self.sent.append({"chat_id": chat_id, "filename": document.filename,
                          "data": document.data, "caption": caption})


def make_settings(tmp_path, **overrides) -> Settings:
    base = dict(
        bot_token=TOKEN,
        webapp_url="https://example.com",
        mode="polling",
        allow_dev_auth=False,
        rate_limit_searches=10,
        rate_limit_window=600,
        cache_ttl=0,
        data_dir=str(tmp_path),
    )
    base.update(overrides)
    return Settings(**base)


def fake_geo(monkeypatch, calls=None, error=None, warnings=None):
    async def fake_geocode(session, settings, query):
        if calls is not None:
            calls["geocode"] = calls.get("geocode", 0) + 1
        if error:
            raise GeoError(error)
        return {"lat": 55.796127, "lon": 49.106405,
                "displayName": "Казань, Татарстан, Россия", "autoRadius": 6000.0}

    async def fake_overpass(session, settings, query):
        if calls is not None:
            calls["overpass"] = calls.get("overpass", 0) + 1
            calls["query"] = query
        return list(FAKE_ELEMENTS), list(warnings or [])

    monkeypatch.setattr(webmod, "geocode", fake_geocode)
    monkeypatch.setattr(webmod, "fetch_overpass", fake_overpass)


async def with_client(settings, bot=None, fn=None):
    storage = Storage(tmp_path_of(settings) / "test.db")
    app = create_app(settings, bot=bot, storage=storage)
    client = TestClient(TestServer(app))
    await client.start_server()
    try:
        return await fn(client)
    finally:
        await client.close()


def tmp_path_of(settings: Settings):
    from pathlib import Path
    return Path(settings.data_dir)


def init_headers(user_id=555):
    raw = make_init_data(
        {
            "auth_date": int(time.time()),
            "query_id": "AAA",
            "user": json.dumps({"id": user_id, "first_name": "Иван", "username": "ivan"}),
        },
        TOKEN,
    )
    return {"X-Telegram-Init-Data": raw}


# ---------------------------------------------------------------------------
def test_health_index_and_me(tmp_path):
    settings = make_settings(tmp_path)

    async def scenario():
        async def flow(client):
            r = await client.get("/health")
            assert r.status == 200 and (await r.json())["ok"] is True

            r = await client.get("/")
            html = await r.text()
            assert r.status == 200 and "text/html" in r.headers["Content-Type"]
            assert "telegram-web-app.js" in html
            assert "/api/search" in html and "X-Telegram-Init-Data" in html

            r = await client.get("/app")
            assert r.status == 200

            r = await client.get("/api/me", headers=init_headers(777))
            data = await r.json()
            assert r.status == 200 and data["user"]["id"] == 777 and data["searches"] == 0

        return await with_client(settings, fn=flow)

    asyncio.run(scenario())


def test_auth_required_and_bad_signature(tmp_path):
    settings = make_settings(tmp_path)

    async def scenario():
        async def flow(client):
            r = await client.post("/api/search", json={"city": "Казань", "spheres": ["cafe"]})
            assert r.status == 401
            assert "Откройте приложение" in (await r.json())["error"]

            r = await client.post("/api/search", json={"city": "Казань", "spheres": ["cafe"]},
                                  headers={"X-Telegram-Init-Data": "user=%7B%22id%22%3A1%7D&hash=deadbeef"})
            assert r.status == 401

            r = await client.get("/api/me", headers={"Authorization": "tma garbage"})
            assert r.status == 401

        return await with_client(settings, fn=flow)

    asyncio.run(scenario())


def test_search_with_init_data(tmp_path, monkeypatch):
    calls: dict = {}
    fake_geo(monkeypatch, calls=calls, warnings=["Сервер test недоступен, пробую следующий…"])
    settings = make_settings(tmp_path, rate_limit_searches=2)

    async def scenario():
        async def flow(client):
            body = {"city": "Казань", "spheres": ["beauty", "cafe"], "autoRadius": True, "onlyNoSite": True}
            r = await client.post("/api/search", json=body, headers=init_headers(555))
            data = await r.json()
            assert r.status == 200 and data["ok"] is True
            assert len(data["leads"]) == 2
            assert [x["name"] for x in data["leads"]] == ["Салон «Волна»", "Кафе Уют"]
            assert data["leads"][0]["priority"] == "A" and data["leads"][1]["priority"] == "B"
            assert data["counts"] == {"all": 2, "high": 1, "phone": 1}
            assert data["radiusM"] == 6000 and data["found"] == 3
            assert "(around:6000,55.796127,49.106405)" in calls["query"]
            assert any(x["type"] == "warn" for x in data["log"])

            # запросы к Overpass: только выбранные сферы (beauty: 2 части + cafe: 2 части)
            assert calls["query"].count("(around:") == 4

            # второй поиск — лимит исчерпан (2 из 2)
            r = await client.post("/api/search", json=body, headers=init_headers(555))
            assert r.status == 200
            r = await client.post("/api/search", json=body, headers=init_headers(555))
            assert r.status == 429
            assert "Retry-After" in r.headers and "Слишком много" in (await r.json())["error"]

            # другой пользователь не затронут лимитом
            r = await client.post("/api/search", json=body, headers=init_headers(556))
            assert r.status == 200

        return await with_client(settings, fn=flow)

    asyncio.run(scenario())


def test_validation_errors(tmp_path, monkeypatch):
    fake_geo(monkeypatch)
    settings = make_settings(tmp_path)

    async def scenario():
        async def flow(client):
            h = init_headers(555)
            r = await client.post("/api/search", json={"city": "", "spheres": ["cafe"]}, headers=h)
            assert r.status == 400 and "город" in (await r.json())["error"]

            r = await client.post("/api/search", json={"city": "Казань", "spheres": ["nope"]}, headers=h)
            assert r.status == 400 and "сферу" in (await r.json())["error"]

            r = await client.post("/api/search", data="not json", headers={**h, "Content-Type": "application/json"})
            assert r.status == 400

            r = await client.post("/api/search", json={"city": "Казань", "spheres": ["cafe"], "radiusKm": 999}, headers=h)
            assert r.status == 200

        return await with_client(settings, fn=flow)

    asyncio.run(scenario())


def test_geo_error_returns_502(tmp_path, monkeypatch):
    fake_geo(monkeypatch, error="Город «Атлантида» не найден")
    settings = make_settings(tmp_path)

    async def scenario():
        async def flow(client):
            r = await client.post("/api/search", json={"city": "Атлантида", "spheres": ["cafe"]},
                                  headers=init_headers(555))
            data = await r.json()
            assert r.status == 502 and data["ok"] is False
            assert "не найден" in data["error"]

        return await with_client(settings, fn=flow)

    asyncio.run(scenario())


def test_cache_serves_repeat_requests(tmp_path, monkeypatch):
    calls: dict = {}
    fake_geo(monkeypatch, calls=calls)
    settings = make_settings(tmp_path, cache_ttl=60)

    async def scenario():
        async def flow(client):
            body = {"city": "Казань", "spheres": ["beauty", "cafe"], "autoRadius": True, "onlyNoSite": True}
            r1 = await client.post("/api/search", json=body, headers=init_headers(555))
            d1 = await r1.json()
            r2 = await client.post("/api/search", json=body, headers=init_headers(556))
            d2 = await r2.json()
            assert d1.get("cached") is None and d2["cached"] is True
            assert calls["overpass"] == 1
            assert [x["name"] for x in d2["leads"]] == [x["name"] for x in d1["leads"]]

        return await with_client(settings, fn=flow)

    asyncio.run(scenario())


def test_export_sends_csv_to_chat(tmp_path, monkeypatch):
    fake_geo(monkeypatch)
    bot = FakeBot()
    settings = make_settings(tmp_path)

    async def scenario():
        async def flow(client):
            body = {"city": "Казань", "spheres": ["beauty", "cafe"], "autoRadius": True, "onlyNoSite": True}
            data = await (await client.post("/api/search", json=body, headers=init_headers(555))).json()

            r = await client.post("/api/export", json={"city": "Казань", "leads": data["leads"]},
                                  headers=init_headers(555))
            assert r.status == 200 and (await r.json())["sent"] == 2

            sent = bot.sent[-1]
            assert sent["chat_id"] == 555
            assert sent["filename"].startswith("leadfinder_") and sent["filename"].endswith(".csv")
            text = sent["data"].decode("utf-8-sig")
            lines = text.split("\r\n")
            assert lines[0].startswith("Приоритет;Балл;Название")
            assert "Высокий;95;Салон «Волна»" in lines[1]
            assert "Средний;70;Кафе Уют" in lines[2]

            r = await client.post("/api/export", json={"city": "Казань", "leads": []}, headers=init_headers(555))
            assert r.status == 400

            # без бота — честная ошибка
            r = await client.post("/api/export", json={"city": "x", "leads": data["leads"]},
                                  headers=init_headers(555))

        return await with_client(settings, bot=bot, fn=flow)

    asyncio.run(scenario())


def test_export_without_bot_returns_503(tmp_path, monkeypatch):
    fake_geo(monkeypatch)
    settings = make_settings(tmp_path)

    async def scenario():
        async def flow(client):
            r = await client.post("/api/export", json={"city": "Казань",
                                                       "leads": [{"name": "X", "priority": "A"}]},
                                  headers=init_headers(555))
            assert r.status == 503

        return await with_client(settings, fn=flow)

    asyncio.run(scenario())


def test_dev_auth_mode(tmp_path, monkeypatch):
    fake_geo(monkeypatch)
    settings = make_settings(tmp_path, allow_dev_auth=True, mode="polling")

    async def scenario():
        async def flow(client):
            r = await client.post("/api/search", json={"city": "Казань", "spheres": ["beauty", "cafe"]})
            assert r.status == 200

        return await with_client(settings, fn=flow)

    asyncio.run(scenario())
