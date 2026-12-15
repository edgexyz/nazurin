import asyncio
from dataclasses import dataclass
from pathlib import Path
from time import time

import aiofiles.os
from aiogram import Bot, flags
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ChatAction, ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import FSInputFile, InputMediaPhoto, InputMediaVideo, Message

from nazurin import config
from nazurin.database import Database
from nazurin.models import Animation, File, Illust, Image, Media
from nazurin.sites import SiteManager
from nazurin.storage import Storage
from nazurin.utils import logger
from nazurin.utils.decorators import retry_after
from nazurin.utils.exceptions import AlreadyExistsError, NazurinError
from nazurin.utils.helpers import (
    TG_VIDEO_FILE_SIZE_LIMIT,
    handle_bad_request,
    prepare_video_for_telegram,
    remove_files_older_than,
    resize_image_for_telegram,
    sanitize_caption,
)

TG_GROUP_NUMBER_LIMIT = 10
TG_GROUP_SIZE_LIMIT = 50 * 1024 * 1024  # 50 MB


@dataclass
class _PreparedMedia:
    item: Media
    path: str | Path
    size: int
    width: int = 0
    height: int = 0
    duration: int = 0


class NazurinBot(Bot):
    send_message = retry_after(Bot.send_message)

    def __init__(self, *args, **kwargs):
        session = AiohttpSession(proxy=config.PROXY) if config.PROXY else None
        super().__init__(
            *args,
            token=config.TOKEN,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
            session=session,
            **kwargs,
        )
        self.sites = SiteManager()
        self.storage = Storage()
        self.cleanup_task = None

    def init(self):
        self.sites.load()
        self.storage.load()

    async def on_startup(self):
        self.cleanup_task = asyncio.create_task(self.cleanup_temp_dir())

    async def on_shutdown(self):
        if self.cleanup_task:
            self.cleanup_task.cancel()

    @staticmethod
    async def _prepare_media_items(illust: Illust) -> list[_PreparedMedia]:
        prepared_items: list[_PreparedMedia] = []
        for item in illust.media:
            if isinstance(item, Image):
                resized_path = await resize_image_for_telegram(item.path)
                size = await aiofiles.os.path.getsize(resized_path)
                prepared_items.append(
                    _PreparedMedia(item, resized_path, size, item.width, item.height),
                )
            else:
                prepared = await prepare_video_for_telegram(
                    item, TG_VIDEO_FILE_SIZE_LIMIT
                )
                if prepared is None:
                    logger.warning(
                        "Video {} exceeds Telegram 50MB limit and has no smaller "
                        "variant, skipping in gallery",
                        item.name,
                    )
                    continue
                prepared_items.append(
                    _PreparedMedia(
                        item,
                        prepared.path,
                        prepared.size,
                        prepared.width,
                        prepared.height,
                        item.duration,
                    ),
                )
        return prepared_items

    @staticmethod
    def _group_media(
        prepared_items: list[_PreparedMedia],
    ) -> list[list[_PreparedMedia]]:
        # Split media items into groups of max 10 items and max 50MB each
        groups: list[list[_PreparedMedia]] = []
        current_group: list[_PreparedMedia] = []
        current_size = 0

        for entry in prepared_items:
            if current_group and (
                len(current_group) >= TG_GROUP_NUMBER_LIMIT
                or current_size + entry.size > TG_GROUP_SIZE_LIMIT
            ):
                groups.append(current_group)
                current_group = []
                current_size = 0
            current_group.append(entry)
            current_size += entry.size

        if current_group:
            groups.append(current_group)
        return groups

    @retry_after
    @flags.chat_action(ChatAction.UPLOAD_PHOTO)
    async def send_single_photo(
        self,
        entry: _PreparedMedia,
        caption: str,
        chat_id: int,
        reply_to: int | None = None,
    ):
        await self.send_photo(
            chat_id,
            FSInputFile(entry.path),
            caption=caption,
            reply_to_message_id=reply_to,
        )

    @retry_after
    @flags.chat_action(ChatAction.UPLOAD_VIDEO)
    async def send_single_video(
        self,
        entry: _PreparedMedia,
        caption: str,
        chat_id: int,
        reply_to: int | None = None,
    ):
        await self.send_video(
            chat_id,
            FSInputFile(entry.path),
            width=entry.width or None,
            height=entry.height or None,
            duration=entry.duration or None,
            supports_streaming=True,
            caption=caption,
            reply_to_message_id=reply_to,
        )

    @retry_after
    @flags.chat_action(ChatAction.UPLOAD_VIDEO)
    async def send_single_animation(
        self,
        entry: _PreparedMedia,
        caption: str,
        chat_id: int,
        reply_to: int | None = None,
    ):
        await self.send_animation(
            chat_id,
            FSInputFile(entry.path),
            width=entry.width or None,
            height=entry.height or None,
            duration=entry.duration or None,
            caption=caption,
            reply_to_message_id=reply_to,
        )

    @retry_after
    @flags.chat_action(ChatAction.UPLOAD_PHOTO)
    async def send_single_group(
        self,
        group: list[_PreparedMedia],
        caption: str,
        chat_id: int,
        reply_to: int | None = None,
    ):
        media: list[InputMediaPhoto | InputMediaVideo] = []
        for entry in group:
            if isinstance(entry.item, Image):
                media.append(InputMediaPhoto(media=FSInputFile(entry.path)))
            else:
                media.append(
                    InputMediaVideo(
                        media=FSInputFile(entry.path),
                        width=entry.width or None,
                        height=entry.height or None,
                        duration=entry.duration or None,
                        supports_streaming=True,
                    ),
                )
        media[0].caption = caption
        await self.send_media_group(chat_id, media, reply_to_message_id=reply_to)

    async def send_media(
        self,
        illust: Illust,
        chat_id: int,
        reply_to: int | None = None,
    ):
        caption = sanitize_caption(illust.caption)
        if not illust.has_media():
            raise NazurinError("No media to send, try download option.")

        prepared_items = await self._prepare_media_items(illust)
        if not prepared_items:
            notice = (
                f"{caption}\n\n"
                "(Media exceeds Telegram 50MB limit and was skipped in gallery.)"
            ).strip()
            await self.send_message(
                chat_id,
                notice,
                reply_to_message_id=reply_to,
            )
            return

        groups = self._group_media(prepared_items)
        for group in groups:
            if len(group) == 1:
                entry = group[0]
                if isinstance(entry.item, Image):
                    await self.send_single_photo(entry, caption, chat_id, reply_to)
                elif isinstance(entry.item, Animation):
                    await self.send_single_animation(entry, caption, chat_id, reply_to)
                else:
                    await self.send_single_video(entry, caption, chat_id, reply_to)
            else:
                await self.send_single_group(group, caption, chat_id, reply_to)

    async def send_illust(
        self,
        illust: Illust,
        message: Message | None = None,
        chat_id: int | None = None,
    ):
        reply_to = message.message_id if message else None
        if not chat_id:
            chat_id = message.chat.id
        elif not message or chat_id != message.chat.id:
            # Sending to different chat, can't reply
            reply_to = None
        try:
            await illust.download()
            await self.send_media(illust, chat_id, reply_to)
        except TelegramBadRequest as error:
            await handle_bad_request(message, error)

    @retry_after
    @flags.chat_action(ChatAction.UPLOAD_DOCUMENT)
    async def send_doc(self, file: File, chat_id, message_id=None):
        await self.send_document(
            chat_id,
            FSInputFile(file.path),
            disable_content_type_detection=True,
            reply_to_message_id=message_id,
        )

    async def send_docs(
        self,
        illust: Illust,
        message: Message | None = None,
        chat_id=None,
    ):
        if message:
            message_id = message.message_id
            if not chat_id:
                chat_id = message.chat.id
        else:
            message_id = None  # Sending to channel, no message to reply
        for file in illust.all_files:
            await self.send_doc(file, chat_id, message_id)

    async def send_to_gallery(
        self,
        urls: list[str],
        illust: Illust,
        message: Message | None = None,
    ):
        if not illust.has_media():
            await self.send_message(config.GALLERY_ID, "\n".join(urls))
        elif (
            message
            and message.forward_origin is not None
            and message.photo
            # If there're multiple images or non-image media,
            # send a new message instead of forwarding an existing one,
            # since we currently can't forward albums or video links correctly.
            and illust.is_single_image()
        ):
            await message.forward(config.GALLERY_ID)
        else:
            await self.send_illust(illust, message, config.GALLERY_ID)

    async def update_collection(
        self,
        urls: list[str],
        message: Message | None = None,
    ):
        result = self.sites.match(urls)
        if not result:
            raise NazurinError("No source matched")
        logger.info(
            "Collection update: source={}, match={}",
            result.source.name,
            result.match.groups(),
        )

        illust, document = await self.sites.handle_update(result)

        db = Database().driver()
        collection = db.collection(document.collection)
        if await collection.document(document.id).exists():
            raise AlreadyExistsError

        # Send / Forward to gallery & Save to album
        await illust.download()
        if config.GALLERY_ID:
            await self.send_to_gallery(urls, illust, message)

        await self.storage.store(illust)
        document.data["collected_at"] = time()
        await collection.insert(document.id, document.data)
        return True

    async def cleanup_temp_dir(self):
        if config.CLEANUP_INTERVAL == 0:
            return
        while True:
            logger.info("Cleaning up temporary directory")
            try:
                await remove_files_older_than(config.TEMP_DIR, 1)
                logger.info("Cleaned up temporary directory")
            # pylint: disable=broad-except
            except Exception as error:
                logger.error("Failed to clean up temporary directory: {}", error)
            await asyncio.sleep(config.CLEANUP_INTERVAL * 86400)
