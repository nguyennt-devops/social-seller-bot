"""Resolve recorded payment exceptions without changing webhook receipt identity."""

from __future__ import annotations

import time
from dataclasses import replace
from typing import TYPE_CHECKING

from app.errors import ShopError

if TYPE_CHECKING:
    from app.config import Config
    from app.storage.database import Database


OPEN_ISSUE = "(status='review' OR (status='ignored' AND reason='missing_reference'))"


def check_receipt(row, cfg: Config, usdt_wallet: str = ''):
    if row is None:
        raise ShopError('Không tìm thấy giao dịch.', 'payment_not_found', 404)
    if not (
        row['status'] == 'review'
        or (row['status'] == 'ignored' and row['reason'] == 'missing_reference')
    ):
        raise ShopError(
            'Giao dịch đã được xử lý. Vui lòng tải lại danh sách.', 'payment_resolved', 409
        )
    if row['transfer_type'] != 'IN':
        raise ShopError(
            'Giao dịch không vào đúng tài khoản nhận của cửa hàng.', 'wrong_destination', 409
        )
    if row['gateway'] == 'USDT_BEP20':
        expected_wallet = (usdt_wallet or cfg.usdt_bep20_wallet).strip().lower()
        if not expected_wallet or row['account_number'].strip().lower() != expected_wallet:
            raise ShopError(
                'Giao dịch không vào đúng ví nhận USDT của cửa hàng.', 'wrong_destination', 409
            )
    elif row['account_number'] != cfg.bank_account or row['gateway'] != cfg.pay2s_gateway.upper():
        raise ShopError(
            'Giao dịch không vào đúng tài khoản nhận của cửa hàng.', 'wrong_destination', 409
        )


async def check_saved_receipt(conn, receipt, cfg: Config, usdt_wallet: str):
    if receipt is not None and receipt['gateway'] != 'USDT_BEP20' and receipt['topup_id']:
        topup = await (
            await conn.execute(
                'SELECT bank_account, bank_gateway FROM topups WHERE id=?', (receipt['topup_id'],)
            )
        ).fetchone()
        if topup is not None:
            cfg = replace(
                cfg,
                bank_account=topup['bank_account'] or cfg.bank_account,
                pay2s_gateway=topup['bank_gateway'] or cfg.pay2s_gateway,
            )
    check_receipt(receipt, cfg, usdt_wallet)


async def target(conn, reference: str, amount: int):
    row = await (
        await conn.execute(
            """SELECT t.*, u.full_name, u.username FROM topups t
        JOIN users u ON u.user_id=t.user_id WHERE t.reference=? COLLATE NOCASE""",
            (reference.strip(),),
        )
    ).fetchone()
    if row is None:
        raise ShopError(
            'Không tìm thấy mã nạp. Nhập mã nạp có sẵn của đúng khách hàng.', 'topup_not_found', 404
        )
    credited = await (
        await conn.execute(
            "SELECT 1 FROM pay2s_transactions WHERE topup_id=? AND status='credited'", (row['id'],)
        )
    ).fetchone()
    if row['status'] == 'approved' or credited:
        raise ShopError(
            'Yêu cầu nạp đã được cộng ví. Không thể cộng thêm lần nữa.', 'topup_credited', 409
        )
    if row['amount'] != amount:
        raise ShopError(
            'Số tiền thực nhận chưa khớp yêu cầu. Cần mã nạp của đúng khách với số tiền khớp giao dịch.',
            'amount_mismatch',
            409,
        )
    return row


async def preview_target(database: Database, cfg: Config, issue_id: int, reference: str):
    settings = await database.payment_settings(cfg)
    cfg = await database.bank_config(cfg)
    async with database.connect() as conn:
        receipt = await (
            await conn.execute('SELECT * FROM pay2s_transactions WHERE id=?', (issue_id,))
        ).fetchone()
        await check_saved_receipt(conn, receipt, cfg, settings['usdt_bep20_wallet'])
        return dict(await target(conn, reference, receipt['amount']))


async def resolve_issue(
    database: Database,
    cfg: Config,
    issue_id: int,
    admin_id: int,
    action: str,
    reference: str,
    note: str,
):
    settings = await database.payment_settings(cfg)
    cfg = await database.bank_config(cfg)
    async with database.connect() as conn:
        await conn.execute('BEGIN IMMEDIATE')
        receipt = await (
            await conn.execute('SELECT * FROM pay2s_transactions WHERE id=?', (issue_id,))
        ).fetchone()
        # Dismissal also requires an open exception, but never moves money.
        if receipt is None:
            raise ShopError('Không tìm thấy giao dịch.', 'payment_not_found', 404)
        if not (
            receipt['status'] == 'review'
            or (receipt['status'] == 'ignored' and receipt['reason'] == 'missing_reference')
        ):
            raise ShopError('Giao dịch đã được xử lý.', 'payment_resolved', 409)
        stamp = int(time.time())
        topup = None
        if action == 'credit':
            await check_saved_receipt(conn, receipt, cfg, settings['usdt_bep20_wallet'])
            topup = await target(conn, reference, receipt['amount'])
            await conn.execute(
                "UPDATE topups SET status='approved', processed_at=?, processed_by=? WHERE id=?",
                (stamp, admin_id, topup['id']),
            )
            await conn.execute(
                'UPDATE users SET balance=balance+?, total_topup=total_topup+? WHERE user_id=?',
                (receipt['amount'], receipt['amount'], topup['user_id']),
            )
            # Keep the original reference for idempotent webhook retries, even
            # when the admin links a different request. Store that link in audit.
            await conn.execute(
                "UPDATE pay2s_transactions SET status='credited', topup_id=? WHERE id=?",
                (topup['id'], issue_id),
            )
        elif action == 'dismiss':
            await conn.execute(
                "UPDATE pay2s_transactions SET status='ignored', reason='admin_dismissed' WHERE id=?",
                (issue_id,),
            )
        else:
            raise ShopError('Thao tác xử lý không hợp lệ.', 'invalid_resolution', 422)
        await conn.execute(
            """INSERT INTO payment_issue_resolutions
            (transaction_id, action, topup_id, original_reason, note, admin_id, resolved_at)
            VALUES(?,?,?,?,?,?,?)""",
            (
                issue_id,
                action,
                topup['id'] if topup else None,
                receipt['reason'],
                note.strip(),
                admin_id,
                stamp,
            ),
        )
        await conn.commit()
        return dict(topup) if topup else None
