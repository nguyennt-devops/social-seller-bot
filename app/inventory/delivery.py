"""Create one TXT/ZIP on disk with bounded buffers and cancellation-safe cleanup."""

import asyncio
import sqlite3
import threading
import zipfile
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from tempfile import TemporaryDirectory

from app.constants import ORDER_BATCH_SIZE
from app.errors import ShopError
from app.inventory.formats import format_fields, validate_accounts


class ExportCancelled(Exception):
    pass


def _export(database_path, order, directory, zip_threshold, max_bytes, cancelled):
    filename = order['order_id'] + '.txt'
    path = Path(directory) / filename
    # Read-only connection; the transaction keeps a consistent snapshot of the order.
    conn = sqlite3.connect(Path(database_path).resolve().as_uri() + '?mode=ro', uri=True)
    conn.row_factory = sqlite3.Row
    try:
        fields = format_fields(order['format'])
        conn.execute('BEGIN')
        cursor = conn.execute(
            f'SELECT {", ".join(fields)} FROM inventory WHERE order_id=? ORDER BY id',
            (order['id'],),
        )
        size = 0
        count = 0
        with path.open('wb') as output:
            while batch := cursor.fetchmany(ORDER_BATCH_SIZE):
                if cancelled.is_set():
                    raise ExportCancelled
                selected = validate_accounts(order['format'], batch)
                for row in batch:
                    line = ('|'.join(row[field] or '' for field in selected) + '\n').encode('utf-8')
                    size += len(line)
                    if size > max_bytes:
                        raise ShopError(
                            'Đơn hàng quá lớn để giao trong một file. Vui lòng giảm số lượng.',
                            'delivery_too_large',
                            422,
                        )
                    output.write(line)
                    count += 1
        if count != order['quantity']:
            raise ShopError('Chưa thể tải hàng. Vui lòng gửi mã đơn cho hỗ trợ.')
    finally:
        conn.close()
    if size > zip_threshold:
        archive_path = path.with_suffix('.zip')
        with zipfile.ZipFile(archive_path, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            with path.open('rb') as source, archive.open(filename, 'w') as target:
                while chunk := source.read(64 * 1024):
                    if cancelled.is_set():
                        raise ExportCancelled
                    target.write(chunk)
        path.unlink()
        return archive_path
    return path


@asynccontextmanager
async def order_file(db, order_id, user_id, cfg):
    order = await db.order_info(order_id, user_id)
    with TemporaryDirectory(prefix='seller-order-') as directory:
        cancelled = threading.Event()
        task = asyncio.create_task(
            asyncio.to_thread(
                _export,
                db.path,
                dict(order),
                directory,
                cfg.order_zip_threshold_mb * 1024 * 1024,
                db.max_order_bytes,
                cancelled,
            )
        )
        try:
            # wait() leaves the owned worker running when this request is cancelled.
            await asyncio.wait({task})
            path = task.result()
        except asyncio.CancelledError:
            # to_thread keeps running after cancellation: stop and join before unlinking files.
            cancelled.set()
            with suppress(Exception):
                await task
            raise
        yield order, path
