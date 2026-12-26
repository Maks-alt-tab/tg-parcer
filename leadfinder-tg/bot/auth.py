"""Проверка подписи Telegram WebApp initData.

Документация: https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app

Алгоритм:
  1. Из initData убираем поле hash.
  2. Остальные поля сортируем по имени и склеиваем строками key=value через \\n.
  3. secret_key = HMAC_SHA256(key="WebAppData", msg=bot_token)
  4. Подпись = hex(HMAC_SHA256(key=secret_key, msg=data_check_string))
  5. Сравниваем с полученным hash за постоянное время.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

DEFAULT_MAX_AGE = 24 * 3600  # initData старше суток считаем недействительным


class AuthError(Exception):
    """initData не прошёл проверку."""


def validate_init_data(
    init_data: str,
    bot_token: str,
    max_age: int = DEFAULT_MAX_AGE,
    now: float | None = None,
) -> dict:
    """Возвращает {"user": {...}, "auth_date": int, "raw": {...}} или бросает AuthError."""
    if not init_data or not isinstance(init_data, str):
        raise AuthError("Пустой initData")

    pairs = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=False))
    received_hash = pairs.pop("hash", None)
    if not received_hash:
        raise AuthError("В initData нет подписи")

    check_string = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    calculated = hmac.new(secret_key, check_string.encode("utf-8"), hashlib.sha256).hexdigest()

    if not hmac.compare_digest(calculated, received_hash):
        raise AuthError("Неверная подпись initData")

    try:
        auth_date = int(pairs.get("auth_date", "0"))
    except ValueError as exc:
        raise AuthError("Некорректный auth_date") from exc
    if auth_date <= 0:
        raise AuthError("Нет auth_date")

    current = time.time() if now is None else now
    if current - auth_date > max_age:
        raise AuthError("initData устарел — переоткройте приложение")
    if auth_date - current > 300:  # допускаем небольшое расхождение часов
        raise AuthError("auth_date из будущего")

    try:
        user = json.loads(pairs.get("user", "{}"))
    except (ValueError, TypeError):
        user = {}
    if not isinstance(user, dict) or not user.get("id"):
        raise AuthError("В initData нет пользователя")

    return {"user": user, "auth_date": auth_date, "raw": pairs}


def make_init_data(fields: dict, bot_token: str) -> str:
    """Собрать подписанный initData — нужно только для тестов."""
    from urllib.parse import urlencode

    pairs = {k: str(v) for k, v in fields.items()}
    check_string = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    pairs["hash"] = hmac.new(secret_key, check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    return urlencode(pairs)
