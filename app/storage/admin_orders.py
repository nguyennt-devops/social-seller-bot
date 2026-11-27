"""List paid orders for the admin dashboard."""

from app.storage.database import Database


async def list_orders(database: Database, *, status: str, query: str, offset: int, limit: int):
    filters = []
    parameters: list[str | int] = []
    if status != 'all':
        filters.append(
            'o.delivered_at IS NOT NULL' if status == 'delivered' else 'o.delivered_at IS NULL'
        )
    if query := query.strip().casefold():
        filters.append(
            """(instr(casefold(o.order_id), ?) > 0
            OR instr(casefold(o.product_name), ?) > 0
            OR instr(casefold(u.full_name), ?) > 0
            OR instr(casefold(u.username), ?) > 0
            OR CAST(o.user_id AS TEXT) = ?)"""
        )
        parameters.extend((query, query, query, query.removeprefix('@') or query, query))
    source = """ FROM orders o JOIN users u ON u.user_id=o.user_id
        LEFT JOIN order_warranties w ON w.replacement_id=o.id
        LEFT JOIN orders original ON original.id=w.original_id"""
    if filters:
        source += ' WHERE ' + ' AND '.join(filters)

    async with database.connect() as connection:
        if query:
            await connection.create_function('casefold', 1, lambda value: (value or '').casefold())
        await connection.execute('BEGIN')
        count = await (await connection.execute('SELECT COUNT(*)' + source, parameters)).fetchone()
        rows = await (
            await connection.execute(
                """SELECT o.order_id, o.product_id, o.product_name, o.quantity, o.amount,
                o.created_at, o.delivered_at, o.format, o.user_id, u.full_name, u.username,
                original.order_id AS original_order_id,
                CASE WHEN w.replacement_id IS NULL THEN o.quantity - COALESCE((
                    SELECT SUM(child.quantity) FROM order_warranties issued
                    JOIN orders child ON child.id=issued.replacement_id
                    WHERE issued.original_id=o.id
                ), 0) ELSE 0 END AS warranty_remaining"""
                + source
                + ' ORDER BY o.id DESC LIMIT ? OFFSET ?',
                (*parameters, limit, offset),
            )
        ).fetchall()
    total = count[0] if count else 0
    return {
        'items': [dict(row) for row in rows],
        'total': total,
        'has_more': offset + len(rows) < total,
    }
