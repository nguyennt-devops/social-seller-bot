import asyncio
import base64
import io
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
from aiogram.exceptions import TelegramForbiddenError, TelegramNetworkError, TelegramRetryAfter
from aiogram.methods import SendMessage
from PIL import Image

from app.api.application import create_app
from app.config import Config
from app.storage.announcements import claim_announcement, update_announcement_delivery
from app.storage.database import Database
from app.storage.restocks import DELIVERY_LEASE_SECONDS, subscribe_customer
from app.telegram.announcements import AnnouncementNotifier, announcement_parts
from app.telegram.restocks import RestockNotifier


def image_data_url():
    output = io.BytesIO()
    Image.new('RGBA', (120, 80), (40, 140, 90, 150)).save(output, format='PNG')
    return 'data:image/png;base64,' + base64.b64encode(output.getvalue()).decode()


class AnnouncementTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.database = Database(str(Path(self.directory.name) / 'shop.db'))
        await self.database.initialize()
        self.configuration = Config(bot_token='123456:TEST', admin_ids=frozenset({999}))
        for user_id in (1, 2, 3, 999):
            await self.database.ensure_user(user_id, None, str(user_id))
        for user_id in (1, 2, 999):
            await subscribe_customer(self.database, user_id)
        key = await self.database.get_or_create_api_key(999)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(create_app(self.configuration, self.database)),
            base_url='http://test',
            headers={'Authorization': f'Bearer {key}'},
        )
        self.bot = AsyncMock()
        self.bot.send_photo.return_value = SimpleNamespace(
            photo=[SimpleNamespace(file_id='cached-photo')]
        )
        self.notifier = AnnouncementNotifier(self.database, self.configuration.admin_ids)

    async def asyncTearDown(self):
        await self.client.aclose()
        self.directory.cleanup()

    async def create(self, text='Hello customers', image=None, request_id=None):
        return await self.client.post(
            '/api/admin/announcements',
            json={
                'request_id': str(request_id or uuid4()),
                'text': text,
                'image_data_url': image,
            },
        )

    async def test_text_photo_and_caption_broadcasts_snapshot_only_started_customers(self):
        for text, image in [
            ('First message', None),
            ('', image_data_url()),
            ('Photo and text', image_data_url()),
        ]:
            with self.subTest(text=text):
                response = await self.create(text, image)
                self.assertEqual(response.status_code, 202, response.text)
                self.assertEqual(response.json()['total'], 2)
        await subscribe_customer(self.database, 3)
        for _ in range(6):
            await self.notifier.deliver_next(self.bot)
        self.assertEqual(self.bot.send_message.await_count, 2)
        self.assertEqual(self.bot.send_photo.await_count, 4)
        self.assertEqual({call.args[0] for call in self.bot.send_photo.await_args_list}, {1, 2})
        self.assertIsNone(self.bot.send_message.await_args.kwargs['parse_mode'])
        history = (await self.client.get('/api/admin/announcements')).json()
        self.assertEqual(history['audience'], 3)
        self.assertTrue(
            all(item['sent'] == 2 and item['pending'] == 0 for item in history['items'])
        )

    async def test_bold_ranges_survive_trimming_and_caption_split(self):
        body = {
            'request_id': str(uuid4()),
            'text': '  🛒' + 'a' * 1024 + '<b>literal</b>  ',
            'bold_ranges': [[2, 1028]],
            'image_data_url': image_data_url(),
        }
        first = await self.client.post('/api/admin/announcements', json=body)
        self.assertEqual(first.status_code, 202, first.text)
        self.assertEqual(first.json()['bold_ranges'], [[0, 1026]])
        invalid = await self.client.post(
            '/api/admin/announcements', json={**body, 'bold_ranges': [[3, 5]]}
        )
        self.assertEqual(invalid.status_code, 422)
        conflict = await self.client.post(
            '/api/admin/announcements', json={**body, 'bold_ranges': []}
        )
        self.assertEqual(conflict.status_code, 409)
        await self.notifier.deliver_next(self.bot)
        await self.notifier.deliver_next(self.bot)
        caption = self.bot.send_photo.await_args.kwargs
        message = self.bot.send_message.await_args
        self.assertEqual(
            [(e.type, e.offset, e.length) for e in caption['caption_entities']],
            [('bold', 0, 1024)],
        )
        self.assertEqual(
            [(e.type, e.offset, e.length) for e in message.kwargs['entities']],
            [('bold', 0, 2)],
        )
        self.assertEqual(message.args[1], 'aa<b>literal</b>')
        self.assertIsNone(message.kwargs['parse_mode'])

    async def test_idempotency_prevents_duplicate_campaign_and_rejects_changed_payload(self):
        request_id = str(uuid4())
        first, second = await asyncio.gather(
            self.create('One campaign', image_data_url(), request_id),
            self.create('One campaign', image_data_url(), request_id),
        )
        self.assertEqual(first.json()['id'], second.json()['id'])
        self.assertEqual((await self.create('Different text', None, request_id)).status_code, 409)
        self.assertEqual(
            len((await self.client.get('/api/admin/announcements')).json()['items']), 1
        )

    async def test_validation_and_authorization_reject_invalid_content_before_queueing(self):
        for text, image in [
            ('', None),
            (' ' * 2, None),
            ('x' * 12001, None),
            ('x', 'data:image/png;base64,bad!'),
            ('x', 'https://example.com/image.jpg'),
            ('x', 'data:image/png;base64,' + base64.b64encode(b'not an image').decode()),
        ]:
            self.assertEqual((await self.create(text, image)).status_code, 422)
        for method, path, payload in [
            ('GET', '/api/admin/announcements', {}),
            (
                'POST',
                '/api/admin/announcements',
                {'json': {'request_id': str(uuid4()), 'text': 'Hello'}},
            ),
            ('GET', '/api/admin/announcements/1/image', {}),
        ]:
            response = await self.client.request(
                method, path, headers={'Authorization': 'Bearer invalid'}, **payload
            )
            self.assertEqual(response.status_code, 401)
        self.assertEqual((await self.client.get('/api/admin/announcements')).json()['items'], [])

    async def test_normalized_image_is_authenticated_and_cached_for_remaining_customers(self):
        created = (await self.create('<b>Literal text</b>', image_data_url())).json()
        response = await self.client.get(f'/api/admin/announcements/{created["id"]}/image')
        self.assertEqual(response.headers['content-type'], 'image/jpeg')
        with Image.open(io.BytesIO(response.content)) as image:
            self.assertEqual(image.mode, 'RGB')
        await self.notifier.deliver_next(self.bot)
        await self.notifier.deliver_next(self.bot)
        self.assertEqual(self.bot.send_photo.await_args.kwargs['photo'], 'cached-photo')
        self.assertEqual(self.bot.send_photo.await_args.kwargs['caption'], '<b>Literal text</b>')
        self.assertIsNone(self.bot.send_photo.await_args.kwargs['parse_mode'])

    async def test_long_caption_resumes_from_next_message_without_resending_photo(self):
        text = 'Detailed update. ' * 260
        created = (await self.create(text, image_data_url())).json()
        await self.notifier.deliver_next(self.bot)
        self.assertEqual(self.bot.send_photo.await_count, 1)
        self.bot.send_message.side_effect = TelegramNetworkError(
            method=SendMessage(chat_id=1, text=''), message='offline'
        )
        await self.notifier.deliver_next(self.bot)
        async with self.database.connect() as connection:
            await connection.execute('UPDATE announcement_deliveries SET available_at=0')
            await connection.commit()
        restarted = Database(self.database.path)
        await restarted.initialize()
        self.bot.send_message.side_effect = None
        await AnnouncementNotifier(restarted, self.configuration.admin_ids).deliver_next(self.bot)
        self.assertEqual(self.bot.send_photo.await_count, 1)
        self.assertEqual(
            (await self.client.get('/api/admin/announcements')).json()['items'][0]['sent'], 1
        )
        self.assertEqual(created['id'], 1)

    async def test_blocked_and_rate_limited_users_do_not_lose_their_progress(self):
        await self.create()
        self.bot.send_message.side_effect = TelegramForbiddenError(
            method=SendMessage(chat_id=1, text=''), message='blocked'
        )
        await self.notifier.deliver_next(self.bot)
        self.bot.send_message.side_effect = TelegramRetryAfter(
            method=SendMessage(chat_id=2, text=''), message='slow', retry_after=3
        )
        self.assertEqual(await self.notifier.deliver_next(self.bot), 3)
        item = (await self.client.get('/api/admin/announcements')).json()['items'][0]
        self.assertEqual((item['skipped'], item['pending']), (1, 1))

    async def test_expired_lease_is_recoverable_and_stale_completion_cannot_overwrite_it(self):
        await self.create()
        timestamp = time.time()
        first = await claim_announcement(self.database, timestamp)
        second = await claim_announcement(self.database, timestamp)
        self.assertNotEqual(first['user_id'], second['user_id'])
        self.assertIsNone(await claim_announcement(self.database, timestamp))
        recovered = await claim_announcement(self.database, timestamp + DELIVERY_LEASE_SECONDS + 1)
        await update_announcement_delivery(self.database, first, status='sent', next_part=1)
        self.assertNotEqual(first['lease_token'], recovered['lease_token'])
        async with self.database.connect() as connection:
            status = (
                await (
                    await connection.execute(
                        'SELECT status FROM announcement_deliveries WHERE user_id=1'
                    )
                ).fetchone()
            )[0]
        self.assertEqual(status, 'pending')

    async def test_demo_mode_cannot_send_and_empty_audience_is_rejected(self):
        demo = httpx.AsyncClient(
            transport=httpx.ASGITransport(
                create_app(replace(self.configuration, demo_mode=True), self.database)
            ),
            base_url='http://test',
            headers=self.client.headers,
        )
        async with demo:
            response = await demo.post(
                '/api/admin/announcements', json={'request_id': str(uuid4()), 'text': 'Demo'}
            )
            self.assertEqual(response.status_code, 409)
        async with self.database.connect() as connection:
            await connection.execute('DELETE FROM telegram_customers')
            await connection.commit()
        self.assertEqual((await self.create()).status_code, 422)

    async def test_restart_syncs_users_table_into_audience_except_admins(self):
        await self.database.ensure_user(4, None, 'Four')
        self.assertEqual((await self.client.get('/api/admin/announcements')).json()['audience'], 2)
        await self.database.initialize()
        self.assertEqual((await self.client.get('/api/admin/announcements')).json()['audience'], 4)

    async def test_shared_worker_services_manual_broadcasts_even_without_stock_events(self):
        await self.create()
        worker = RestockNotifier(self.database, self.configuration.admin_ids)
        sent = asyncio.Event()
        self.bot.send_message.side_effect = lambda *arguments, **options: sent.set()
        try:
            await worker.start(self.bot)
            await asyncio.wait_for(sent.wait(), timeout=5)
        finally:
            await worker.stop()
        self.bot.send_message.assert_awaited()


class AnnouncementPartsTests(unittest.TestCase):
    def test_splits_unicode_within_telegram_limits_without_losing_content(self):
        for has_image in (False, True):
            parts = announcement_parts('🛒' * 6000, has_image)
            for kind, text in parts:
                self.assertLessEqual(
                    len(text.encode('utf-16-le')) // 2, 1024 if kind == 'photo' else 4096
                )
            self.assertEqual(''.join(text for _, text in parts), '🛒' * 6000)
        self.assertEqual(announcement_parts('', True), [('photo', '')])
