"""Linking Telegram through the bot: only the browser that requested the link may use it."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.cabinet.routes import account_linking
from app.services import web_auth_service


@pytest.mark.parametrize(('secret', 'status'), [('s' * 43, 202), ('w' * 43, 410)])
async def test_the_secret_of_another_browser_is_refused(monkeypatch, secret, status):
    data = {'status': 'pending', 'poll_secret_hash': web_auth_service._hash_poll_secret('s' * 43)}
    monkeypatch.setattr(web_auth_service, 'poll_web_auth_token', AsyncMock(return_value=data))
    monkeypatch.setattr(account_linking.RateLimitCache, 'is_ip_rate_limited', AsyncMock(return_value=False))
    monkeypatch.setattr(account_linking, 'get_client_ip', lambda request: '192.0.2.1')
    body = account_linking.LinkTelegramDeepLinkRequest(token='t' * 43, poll_secret=secret)
    with pytest.raises(HTTPException) as refused:
        await account_linking.link_telegram_deeplink(body, None, SimpleNamespace(telegram_id=None), None)
    assert refused.value.status_code == status
