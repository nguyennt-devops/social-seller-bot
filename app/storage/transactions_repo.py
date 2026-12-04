"""Read the deposit ledger without duplicating requests represented by receipts."""

from __future__ import annotations

import time
import unicodedata
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.storage.database import Database


def search_text(value: str) -> str:
    text = unicodedata.normalize('NFD', value.casefold().replace('đ', 'd'))
    return ''.join(char for char in text if not unicodedata.combining(char))


LEDGER = """WITH ledger AS (
    SELECT 'topup' AS kind, t.id, t.reference, t.user_id, u.full_name, u.username,
        t.amount, t.created_at, t.expires_at, t.processed_at AS completed_at,
        CASE t.status WHEN 'approved' THEN 'success' WHEN 'expired' THEN 'expired'
            WHEN 'rejected' THEN 'closed' ELSE 'pending' END AS status,
        CASE WHEN t.status='approved' THEN 'manual' ELSE 'request' END AS source,
        t.status AS reason, NULL AS issue_id
    FROM topups t JOIN users u ON u.user_id=t.user_id
    WHERE NOT EXISTS (
        SELECT 1 FROM pay2s_transactions p
        WHERE p.transfer_type='IN'
          AND (p.topup_id=t.id OR (p.topup_id IS NULL AND p.reference=t.reference COLLATE NOCASE))
          AND (p.status='credited' OR (t.status<>'approved' AND
              (p.status IN ('review', 'already_approved') OR
               (p.status='ignored' AND p.reason IN ('missing_reference', 'admin_dismissed')))))
    )
    UNION ALL
    SELECT 'receipt', p.id, COALESCE(t.reference, p.reference), t.user_id,
        u.full_name, u.username, p.amount, p.received_at, t.expires_at,
        CASE WHEN p.status='credited' THEN COALESCE(r.resolved_at, t.processed_at, p.received_at)
            ELSE r.resolved_at END,
        CASE WHEN p.status='credited' THEN 'success'
            WHEN p.status='review' OR (p.status='ignored' AND p.reason='missing_reference')
            THEN 'review' ELSE 'closed' END,
        CASE WHEN r.action='credit' THEN 'reconciliation'
             WHEN p.gateway='USDT_BEP20' THEN 'usdt_bep20'
             ELSE 'pay2s' END,
        COALESCE(r.original_reason, p.reason), p.id
    FROM pay2s_transactions p
    LEFT JOIN payment_issue_resolutions r ON r.transaction_id=p.id
    LEFT JOIN topups t ON t.id=COALESCE(r.topup_id, p.topup_id,
        (SELECT x.id FROM topups x WHERE x.reference=p.reference COLLATE NOCASE))
    LEFT JOIN users u ON u.user_id=t.user_id
    WHERE p.transfer_type='IN'
) """


async def transactions(database: Database, status='all', query='', offset=0, limit=20):
    async with database.connect() as connection:
        if await database.expire_topups(connection, int(time.time())):
            await connection.commit()
        # Keep totals and the current page consistent while a webhook is writing.
        await connection.execute('BEGIN')
        await connection.create_function('SEARCH_TEXT', 1, search_text, deterministic=True)
        summary = dict(
            await (
                await connection.execute(
                    LEDGER
                    + """SELECT COUNT(*) AS total,
            COALESCE(SUM(status='success'),0) AS success,
            COALESCE(SUM(status='review'),0) AS review,
            COALESCE(SUM(status='expired'),0) AS expired,
            COALESCE(SUM(status='pending'),0) AS pending,
            COALESCE(SUM(status='closed'),0) AS closed,
            COALESCE(SUM(CASE WHEN status='success' THEN amount ELSE 0 END),0) AS credited_amount
            FROM ledger"""
                )
            ).fetchone()
        )
        where = """ WHERE (?='all' OR l.status=?) AND (?='' OR
            instr(SEARCH_TEXT(COALESCE(l.reference,'') || ' ' || COALESCE(l.full_name,'') ||
                ' ' || COALESCE(l.username,'') || ' ' || COALESCE(l.user_id,'') || ' ' ||
                COALESCE(p.external_id,'') || ' ' || COALESCE(p.transaction_number,'')), ?) > 0) """
        parameters = (status, status, search_text(query.strip()), search_text(query.strip()))
        total = (
            await (
                await connection.execute(
                    LEDGER
                    + 'SELECT COUNT(*) FROM ledger l LEFT JOIN pay2s_transactions p ON p.id=l.issue_id'
                    + where,
                    parameters,
                )
            ).fetchone()
        )[0]
        rows = await (
            await connection.execute(
                LEDGER
                + """SELECT l.*, p.external_id, p.content,
            p.gateway, p.account_number, p.transaction_number, p.reference AS original_reference,
            p.topup_id, p.received_at, r.action AS resolution, r.note, r.admin_id,
            r.resolved_at, rt.reference AS resolved_reference, rt.user_id AS resolved_user_id
            FROM ledger l LEFT JOIN pay2s_transactions p ON p.id=l.issue_id
            LEFT JOIN payment_issue_resolutions r ON r.transaction_id=p.id
            LEFT JOIN topups rt ON rt.id=r.topup_id"""
                + where
                + 'ORDER BY l.created_at DESC, l.kind, l.id DESC LIMIT ? OFFSET ?',
                (*parameters, limit, offset),
            )
        ).fetchall()
        items = []
        for row in rows:
            item = {
                key: row[key]
                for key in (
                    'kind',
                    'reference',
                    'user_id',
                    'full_name',
                    'username',
                    'amount',
                    'created_at',
                    'expires_at',
                    'completed_at',
                    'status',
                    'source',
                    'reason',
                )
            }
            item['id'] = f'{row["kind"]}:{row["id"]}'
            item['payment'] = None
            if row['issue_id'] is not None:
                item['payment'] = {
                    key: row[key]
                    for key in (
                        'external_id',
                        'amount',
                        'topup_id',
                        'reason',
                        'received_at',
                        'content',
                        'gateway',
                        'account_number',
                        'transaction_number',
                        'resolution',
                        'note',
                        'admin_id',
                        'resolved_at',
                        'resolved_reference',
                        'resolved_user_id',
                    )
                }
                item['payment'].update(id=row['issue_id'], reference=row['original_reference'])
            items.append(item)
        return {
            'items': items,
            'total': total,
            'has_more': offset + len(items) < total,
            'summary': summary,
        }
