"""Persist admin broadcasts, their images, and progress for each recipient."""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from typing import TYPE_CHECKING

import aiosqlite

from app.errors import ShopError
from app.storage.restocks import DELIVERY_LEASE_SECONDS

if TYPE_CHECKING:
    from app.storage.database import Database


async def initialize_announcement_schema(connection: aiosqlite.Connection) -> None:
    await connection.execute("""CREATE TABLE IF NOT EXISTS announcements (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        request_id TEXT NOT NULL UNIQUE,
        payload_hash TEXT NOT NULL,
        created_by INTEGER NOT NULL,
        text TEXT NOT NULL,
        bold_ranges TEXT NOT NULL DEFAULT '[]',
        image BLOB,
        image_file_id TEXT,
        created_at INTEGER NOT NULL
    )""")
    columns = await (await connection.execute('PRAGMA table_info(announcements)')).fetchall()
    if all(column['name'] != 'bold_ranges' for column in columns):
        await connection.execute(
            "ALTER TABLE announcements ADD COLUMN bold_ranges TEXT NOT NULL DEFAULT '[]'"
        )
    await connection.execute("""CREATE TABLE IF NOT EXISTS announcement_deliveries (
        announcement_id INTEGER NOT NULL REFERENCES announcements(id),
        user_id INTEGER NOT NULL REFERENCES users(user_id),
        status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','sent','skipped')),
        next_part INTEGER NOT NULL DEFAULT 0,
        attempts INTEGER NOT NULL DEFAULT 0,
        available_at REAL NOT NULL DEFAULT 0,
        claimed_until REAL NOT NULL DEFAULT 0,
        lease_token TEXT,
        PRIMARY KEY(announcement_id, user_id)
    )""")
    await connection.execute("""CREATE INDEX IF NOT EXISTS idx_announcement_pending
        ON announcement_deliveries(available_at, claimed_until) WHERE status='pending'""")


def audience_filter(admin_ids: frozenset[int]) -> tuple[str, tuple[int, ...]]:
    identifiers = tuple(sorted(admin_ids))
    exclusion = f' AND user_id NOT IN ({",".join("?" for _ in identifiers)})' if identifiers else ''
    return 'user_id > 0' + exclusion, identifiers


async def audience_count(database: Database, admin_ids: frozenset[int]) -> int:
    condition, parameters = audience_filter(admin_ids)
    async with database.connect() as connection:
        row = await (
            await connection.execute(
                f'SELECT COUNT(*) FROM telegram_customers WHERE {condition}', parameters
            )
        ).fetchone()
    return row[0]


async def enqueue_announcement(
    database: Database,
    *,
    request_id: str,
    admin_id: int,
    admin_ids: frozenset[int],
    text: str,
    image: bytes | None,
    bold_ranges: list[tuple[int, int]] | None = None,
) -> int:
    formatting = json.dumps(bold_ranges or [])
    payload = hashlib.sha256(text.encode() + b'\0' + (image or b''))
    if bold_ranges:
        payload.update(b'\0' + formatting.encode())
    payload_hash = payload.hexdigest()
    async with database.connect() as connection:
        await connection.execute('BEGIN IMMEDIATE')
        existing = await (
            await connection.execute(
                'SELECT id, created_by, payload_hash FROM announcements WHERE request_id=?',
                (request_id,),
            )
        ).fetchone()
        if existing is not None:
            if existing['created_by'] != admin_id or existing['payload_hash'] != payload_hash:
                raise ShopError(
                    'Yêu cầu gửi đã được sử dụng cho nội dung khác.', 'announcement_conflict', 409
                )
            return existing['id']
        condition, parameters = audience_filter(admin_ids)
        recipients = (
            await (
                await connection.execute(
                    f'SELECT COUNT(*) FROM telegram_customers WHERE {condition}', parameters
                )
            ).fetchone()
        )[0]
        if not recipients:
            raise ShopError('Chưa có khách hàng để nhận thông báo.', 'empty_audience', 422)
        cursor = await connection.execute(
            'INSERT INTO announcements(request_id,payload_hash,created_by,text,image,created_at,bold_ranges) VALUES(?,?,?,?,?,?,?)',
            (request_id, payload_hash, admin_id, text, image, int(time.time()), formatting),
        )
        announcement_id = cursor.lastrowid
        await connection.execute(
            f"""INSERT INTO announcement_deliveries(announcement_id,user_id)
            SELECT ?, user_id FROM telegram_customers WHERE {condition}""",
            (announcement_id, *parameters),
        )
        await connection.commit()
        return announcement_id


async def list_announcements(database: Database, announcement_id: int | None = None) -> list[dict]:
    async with database.connect() as connection:
        rows = await (
            await connection.execute(
                """SELECT announcement.id, announcement.text, announcement.created_at, announcement.bold_ranges,
                announcement.created_by, announcement.image IS NOT NULL AS has_image,
                COUNT(delivery.user_id) AS total,
                COALESCE(SUM(delivery.status='sent'),0) AS sent,
                COALESCE(SUM(delivery.status='skipped'),0) AS skipped,
                COALESCE(SUM(delivery.status='pending'),0) AS pending
            FROM announcements announcement
            LEFT JOIN announcement_deliveries delivery ON delivery.announcement_id=announcement.id
            WHERE (? IS NULL OR announcement.id=?)
            GROUP BY announcement.id ORDER BY announcement.id DESC LIMIT 20""",
                (announcement_id, announcement_id),
            )
        ).fetchall()
    return [{**dict(row), 'bold_ranges': json.loads(row['bold_ranges'])} for row in rows]


async def announcement_image(database: Database, announcement_id: int) -> bytes:
    async with database.connect() as connection:
        row = await (
            await connection.execute(
                'SELECT image FROM announcements WHERE id=?', (announcement_id,)
            )
        ).fetchone()
    if row is None or row['image'] is None:
        raise ShopError('Không tìm thấy ảnh thông báo.', 'image_not_found', 404)
    return row['image']


async def claim_announcement(database: Database, now: float | None = None) -> dict | None:
    timestamp = time.time() if now is None else now
    async with database.connect() as connection:
        await connection.execute('BEGIN IMMEDIATE')
        row = await (
            await connection.execute(
                """SELECT announcement.id, announcement.text, announcement.bold_ranges,
                announcement.image IS NOT NULL AS has_image,
                CASE WHEN announcement.image_file_id IS NULL THEN announcement.image END AS image,
                announcement.image_file_id, delivery.user_id, delivery.next_part, delivery.attempts
            FROM announcement_deliveries delivery
            JOIN announcements announcement ON announcement.id=delivery.announcement_id
            WHERE delivery.status='pending' AND delivery.available_at<=? AND delivery.claimed_until<=?
            ORDER BY delivery.announcement_id, delivery.user_id LIMIT 1""",
                (timestamp, timestamp),
            )
        ).fetchone()
        if row is None:
            return None
        lease_token = secrets.token_hex(16)
        await connection.execute(
            """UPDATE announcement_deliveries SET attempts=attempts+1, claimed_until=?, lease_token=?
            WHERE announcement_id=? AND user_id=?""",
            (timestamp + DELIVERY_LEASE_SECONDS, lease_token, row['id'], row['user_id']),
        )
        await connection.commit()
        return {**dict(row), 'lease_token': lease_token, 'attempts': row['attempts'] + 1}


async def update_announcement_delivery(
    database: Database,
    delivery: dict,
    *,
    status: str = 'pending',
    next_part: int | None = None,
    retry_at: float = 0,
    image_file_id: str | None = None,
) -> None:
    async with database.connect() as connection:
        await connection.execute('BEGIN IMMEDIATE')
        cursor = await connection.execute(
            """UPDATE announcement_deliveries SET status=?, next_part=?, available_at=?,
                claimed_until=0, lease_token=NULL, attempts=CASE WHEN ? IS NULL THEN attempts ELSE 0 END
            WHERE announcement_id=? AND user_id=? AND lease_token=?""",
            (
                status,
                delivery['next_part'] if next_part is None else next_part,
                retry_at,
                next_part,
                delivery['id'],
                delivery['user_id'],
                delivery['lease_token'],
            ),
        )
        if cursor.rowcount and image_file_id:
            await connection.execute(
                'UPDATE announcements SET image_file_id=COALESCE(image_file_id,?) WHERE id=?',
                (image_file_id, delivery['id']),
            )
        await connection.commit()
