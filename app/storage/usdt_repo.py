"""Atomic reconciliation of confirmed BEP-20 Transfer events."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from app.payments.usdt_watcher import UsdtTransfer, format_usdt_units

if TYPE_CHECKING:
    from app.storage.database import Database


async def apply_usdt_transfers(
    database: Database,
    transfers: list[UsdtTransfer],
    wallet: str,
    fallback_rate: int = 26000,
) -> list[dict]:
    """Match incoming USDT BEP-20 transfers to pending topups and credit wallets atomically."""
    credited: list[dict] = []
    wallet_lc = wallet.strip().lower()
    async with database.connect() as connection:
        await connection.execute('BEGIN IMMEDIATE')
        stamp = int(time.time())
        await database.expire_topups(connection, stamp)
        for transaction in sorted(transfers, key=lambda item: (item.timestamp, item.log_index)):
            if (
                transaction.to_address.lower() != wallet_lc
                or transaction.raw_amount <= 0
                or transaction.timestamp > stamp
            ):
                continue
            existing = await (
                await connection.execute(
                    """SELECT * FROM pay2s_transactions
                    WHERE external_id=?
                       OR (gateway='USDT_BEP20' AND account_number=? AND transaction_number=?)""",
                    (transaction.external_id, wallet_lc, transaction.tx_hash.lower()),
                )
            ).fetchone()
            if existing is not None:
                continue

            usdt_text = transaction.usdt_amount
            exact_units = transaction.exact_units
            matching_amount = format_usdt_units(exact_units) if exact_units is not None else ''
            # Keep accepting already-issued two-decimal quotes at their exact value.
            legacy_amount = (
                matching_amount[:-1] if exact_units is not None and exact_units % 10 == 0 else ''
            )
            candidates = list(
                await (
                    await connection.execute(
                        """SELECT * FROM topups
                        WHERE method='usdt_bep20'
                          AND usdt_amount IN (?,?)
                          AND created_at<=?
                          AND expires_at>?
                          AND usdt_wallet=?
                        ORDER BY CASE WHEN status='pending' THEN 0 ELSE 1 END, id DESC""",
                        (
                            matching_amount,
                            legacy_amount,
                            transaction.timestamp,
                            transaction.timestamp,
                            wallet_lc,
                        ),
                    )
                ).fetchall()
            )
            pending_matches = [row for row in candidates if row['status'] in ('pending', 'expired')]
            topup = None
            status = 'review'
            reason = 'topup_not_found'

            if len(pending_matches) == 1:
                topup = pending_matches[0]
                status = 'credited'
                reason = 'matched'
            elif len(pending_matches) > 1:
                topup = pending_matches[0]
                status = 'review'
                reason = 'ambiguous_reference'
            elif candidates:
                topup = candidates[0]
                if topup['status'] == 'approved':
                    status = 'already_approved'
                    reason = 'already_approved'
                elif topup['status'] == 'rejected':
                    status = 'review'
                    reason = 'topup_rejected'
                else:
                    status = 'review'
                    reason = 'topup_expired'
            else:
                # Check if there is any pending USDT topup to surface a clear mismatch reason
                any_pending = await (
                    await connection.execute(
                        "SELECT * FROM topups WHERE method='usdt_bep20' AND status='pending' ORDER BY id DESC LIMIT 1"
                    )
                ).fetchone()
                if any_pending is not None:
                    reason = 'amount_mismatch'

            amount_vnd = (
                int(topup['amount'])
                if topup is not None
                else max(1, (transaction.raw_amount * fallback_rate + 5 * 10**17) // 10**18)
            )
            topup_id = int(topup['id']) if topup is not None else None
            reference = str(topup['reference']) if topup is not None else None
            content = f'{usdt_text} USDT BEP-20 · Từ {transaction.from_address}'

            await connection.execute(
                """INSERT INTO pay2s_transactions(
                    external_id, gateway, account_number, transaction_number,
                    checksum, transfer_type, amount, content, payment_code,
                    topup_id, reference, status, reason, received_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    transaction.external_id,
                    'USDT_BEP20',
                    wallet_lc,
                    f'{transaction.tx_hash.lower()}:{transaction.log_index}',
                    None,
                    'IN',
                    amount_vnd,
                    content,
                    usdt_text,
                    topup_id,
                    reference,
                    status,
                    reason,
                    stamp,
                ),
            )
            if status == 'credited' and topup is not None:
                await connection.execute(
                    "UPDATE topups SET status='approved', processed_at=?, processed_by=NULL WHERE id=?",
                    (stamp, topup['id']),
                )
                await connection.execute(
                    'UPDATE users SET balance=balance+?, total_topup=total_topup+? WHERE user_id=?',
                    (topup['amount'], topup['amount'], topup['user_id']),
                )
                credited.append(
                    {
                        'topup_id': topup['id'],
                        'reference': topup['reference'],
                        'user_id': topup['user_id'],
                        'amount': topup['amount'],
                        'usdt_amount': usdt_text,
                    }
                )
        await connection.commit()
    return credited
