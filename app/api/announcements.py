"""Authenticated composition, history, and image previews for admin broadcasts."""

import asyncio
from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Depends, Request, Response
from pydantic import ValidationError

from app.api.admin_schemas import NewAnnouncement
from app.api.announcement_images import normalize_announcement_image
from app.config import Config
from app.errors import ShopError
from app.storage.announcements import (
    announcement_image,
    audience_count,
    enqueue_announcement,
    list_announcements,
)
from app.storage.database import Database


def register_announcement_routes(
    router: APIRouter,
    database: Database,
    configuration: Config,
    authenticate: Callable[..., Awaitable[int]],
) -> None:
    @router.get('/api/admin/announcements')
    async def history(admin_id: int = Depends(authenticate)):
        return {
            'items': await list_announcements(database),
            'audience': await audience_count(database, configuration.admin_ids),
        }

    @router.get('/api/admin/announcements/{announcement_id}/image')
    async def image(announcement_id: int, admin_id: int = Depends(authenticate)):
        return Response(
            await announcement_image(database, announcement_id), media_type='image/jpeg'
        )

    @router.post('/api/admin/announcements', status_code=202)
    async def create(request: Request, admin_id: int = Depends(authenticate)):
        if configuration.demo_mode:
            raise ShopError('Chế độ demo không gửi thông báo đến khách hàng.', 'demo_mode', 409)
        content = bytearray()
        async for chunk in request.stream():
            content.extend(chunk)
            if len(content) > 12 * 1024 * 1024:
                raise ShopError('Ảnh đính kèm tối đa 8 MB.', 'announcement_too_large', 413)
        try:
            body = NewAnnouncement.model_validate_json(content)
        except ValidationError as error:
            raise ShopError(
                'Thông báo không hợp lệ. Nội dung tối đa 12.000 ký tự.', 'invalid_announcement', 422
            ) from error
        text = body.text.strip()
        if not text and body.image_data_url is None:
            raise ShopError('Vui lòng nhập nội dung hoặc chọn một ảnh.', 'empty_announcement', 422)
        prepared_image = await asyncio.to_thread(normalize_announcement_image, body.image_data_url)
        announcement_id = await enqueue_announcement(
            database,
            request_id=str(body.request_id),
            admin_id=admin_id,
            admin_ids=configuration.admin_ids,
            text=text,
            image=prepared_image,
        )
        return (await list_announcements(database, announcement_id))[0]
