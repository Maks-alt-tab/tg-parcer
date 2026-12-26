"""Тесты проверки Telegram WebApp initData."""
import time

import pytest

from bot.auth import AuthError, make_init_data, validate_init_data

TOKEN = "123456:TEST-TOKEN"


def _fields(user_id: int = 42, auth_date: int | None = None) -> dict:
    return {
        "auth_date": auth_date if auth_date is not None else int(time.time()),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": '{"id":%d,"first_name":"Иван","username":"ivan"}' % user_id,
    }


def test_valid_init_data():
    init = make_init_data(_fields(), TOKEN)
    data = validate_init_data(init, TOKEN)
    assert data["user"]["id"] == 42
    assert data["user"]["first_name"] == "Иван"


def test_tampered_payload_rejected():
    init = make_init_data(_fields(), TOKEN)
    forged = init.replace("ivan", "evil")
    assert forged != init
    with pytest.raises(AuthError, match="подпис"):
        validate_init_data(forged, TOKEN)


def test_wrong_token_rejected():
    init = make_init_data(_fields(), TOKEN)
    with pytest.raises(AuthError):
        validate_init_data(init, "999:OTHER-TOKEN")


def test_expired_rejected():
    init = make_init_data(_fields(auth_date=int(time.time()) - 48 * 3600), TOKEN)
    with pytest.raises(AuthError, match="устарел"):
        validate_init_data(init, TOKEN)


def test_missing_hash_rejected():
    with pytest.raises(AuthError):
        validate_init_data("user=%7B%22id%22%3A1%7D&auth_date=1700000000", TOKEN)


def test_empty_rejected():
    with pytest.raises(AuthError):
        validate_init_data("", TOKEN)


def test_no_user_rejected():
    init = make_init_data({"auth_date": int(time.time())}, TOKEN)
    with pytest.raises(AuthError, match="пользовател"):
        validate_init_data(init, TOKEN)
