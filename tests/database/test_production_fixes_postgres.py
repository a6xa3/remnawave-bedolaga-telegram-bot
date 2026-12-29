"""What customers of this installation must pay and get, checked on a real PostgreSQL."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.config import settings
from app.database.models import Subscription, User
from app.handlers.subscription import common, tariff_purchase as telegram
from app.services import remnawave_retry_queue as retry
from tests.database.test_classic_device_migration_postgres import (
    test_selected_classic_devices_are_priced_and_preserved as _buy_with_classic_row,
)
from tests.database.test_tariff_purchase_devices_postgres import checkout_context


pytestmark = pytest.mark.postgres


async def _subscription(checkout, **fields):
    end = datetime.now(UTC) + timedelta(days=10)
    async with checkout.maker() as db:
        row = {
            'user_id': 1,
            'tariff_id': 7,
            'status': 'active',
            'is_trial': False,
            'start_date': datetime.now(UTC),
            'end_date': end,
            'traffic_limit_gb': 100,
            'device_limit': 1,
            'connected_squads': ['test-squad'],
        } | fields
        db.add(Subscription(**row))
        await db.commit()
    return row['end_date']


async def test_old_subscription_pays_the_tariff_price(postgres_database, monkeypatch):
    async with checkout_context(postgres_database, monkeypatch) as checkout:
        monkeypatch.setattr(settings, 'MULTI_TARIFF_ENABLED', False)
        end = await _subscription(checkout, tariff_id=None, device_limit=5, traffic_limit_gb=0)
        reply = await checkout.send('/purchase-tariff', {'tariff_id': 7, 'period_days': 30})
        assert reply.status_code == 200, reply.text
        async with checkout.maker() as db:
            assert (await db.get(User, 1)).balance_kopeks == 100000 - 30000
            sub = (await db.scalars(select(Subscription))).one()
            assert (sub.tariff_id, sub.device_limit) == (7, 1)
            assert abs(sub.end_date - end - timedelta(days=30)) < timedelta(minutes=1)


async def test_extra_devices_of_a_tariff_are_still_paid_and_kept(postgres_database, monkeypatch):
    async with checkout_context(postgres_database, monkeypatch) as checkout:
        await _subscription(checkout, device_limit=3)
        reply = await checkout.send('/purchase-tariff', {'tariff_id': 7, 'period_days': 30})
        assert reply.status_code == 200, reply.text
        async with checkout.maker() as db:
            assert (await db.get(User, 1)).balance_kopeks == 100000 - 30000 - 2 * 10000
            assert (await db.scalars(select(Subscription))).one().device_limit == 3


async def test_bot_purchase_clears_the_older_cart(postgres_database, monkeypatch):
    await _buy_with_classic_row(postgres_database, monkeypatch, 'telegram', False, base=5, old=5, expected=5)
    telegram.user_cart_service.delete_user_cart.assert_awaited_once_with(1)


async def test_new_payment_in_the_bot_gets_all_the_delivery_attempts(monkeypatch):
    queue = retry.RemnaWaveRetryQueue()
    monkeypatch.setattr(retry, 'remnawave_retry_queue', queue)
    change = {'subscription_id': 1, 'user_id': 1, 'action': 'update'}
    await common.finish_paid_sync(AsyncMock(), None, change)
    queue._queue[0].attempts = 4  # the panel has been down for a while
    await common.finish_paid_sync(AsyncMock(), None, change | {'reset_traffic': True})
    (item,) = queue._queue
    assert (item.attempts, item.reset_traffic) == (0, True)
