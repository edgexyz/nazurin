import importlib
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.types import InputMediaPhoto, InputMediaVideo

from nazurin.models import Animation, Caption, File, Illust, Image, Video, VideoVariant
from nazurin.utils.helpers import PreparedVideo

bot_module = importlib.import_module("nazurin.bot")
NazurinBot = bot_module.NazurinBot
TG_GROUP_NUMBER_LIMIT = bot_module.TG_GROUP_NUMBER_LIMIT
TG_GROUP_SIZE_LIMIT = bot_module.TG_GROUP_SIZE_LIMIT


def _write_bytes(path: str | os.PathLike, data: bytes) -> None:
    Path(path).write_bytes(data)


def _make_bot() -> NazurinBot:
    bot = NazurinBot()
    bot.send_photo = AsyncMock()
    bot.send_video = AsyncMock()
    bot.send_animation = AsyncMock()
    bot.send_media_group = AsyncMock()
    bot.send_message = AsyncMock()
    return bot


def _make_image(tmpdir: str, name: str, size: int = 100) -> Image:
    img = Image(
        name,
        f"https://example.com/{name}",
        width=100,
        height=100,
        _local_dir=tmpdir,
    )
    _write_bytes(img.path, b"i" * size)
    return img


def _make_video(
    tmpdir: str,
    name: str,
    *,
    duration: int = 0,
    data: bytes = b"v",
) -> Video:
    vid = Video(
        name,
        f"https://example.com/{name}",
        width=1280,
        height=720,
        duration=duration,
        _local_dir=tmpdir,
    )
    _write_bytes(vid.path, data)
    return vid


class TestBotMedia(unittest.IsolatedAsyncioTestCase):
    async def test_single_item_dispatch_by_type(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            caption = Caption({"text": "hello"})

            bot = _make_bot()
            img = _make_image(tmpdir, "a.jpg")
            with patch.object(
                bot_module, "resize_image_for_telegram", side_effect=lambda p: p
            ):
                await bot.send_media(Illust(1, [img], caption), chat_id=123, reply_to=9)
            bot.send_photo.assert_awaited_once()
            bot.send_video.assert_not_awaited()
            bot.send_animation.assert_not_awaited()
            bot.send_media_group.assert_not_awaited()

            bot = _make_bot()
            vid = _make_video(tmpdir, "v.mp4", duration=15, data=b"v" * 200)
            await bot.send_media(Illust(2, [vid], caption), chat_id=123, reply_to=9)
            bot.send_video.assert_awaited_once()
            kwargs = bot.send_video.await_args.kwargs
            assert kwargs["supports_streaming"] is True
            assert (kwargs["width"], kwargs["height"], kwargs["duration"]) == (
                1280,
                720,
                15,
            )
            bot.send_animation.assert_not_awaited()

            bot = _make_bot()
            anim = Animation(
                "g.mp4",
                "https://example.com/g.mp4",
                width=500,
                height=500,
                duration=3,
                _local_dir=tmpdir,
            )
            _write_bytes(anim.path, b"g" * 150)
            await bot.send_media(Illust(3, [anim], caption), chat_id=123, reply_to=9)
            bot.send_animation.assert_awaited_once()
            bot.send_video.assert_not_awaited()

    async def test_mixed_media_group_preserves_order_and_animation_as_video(self):
        expected_duration = 61
        with tempfile.TemporaryDirectory() as tmpdir:
            bot = _make_bot()
            img1 = _make_image(tmpdir, "1.jpg")
            img2 = _make_image(tmpdir, "2.jpg")
            vid = _make_video(
                tmpdir, "3.mp4", duration=expected_duration, data=b"v" * 200
            )
            anim = Animation(
                "4.mp4",
                "https://example.com/4.mp4",
                width=400,
                height=400,
                _local_dir=tmpdir,
            )
            _write_bytes(anim.path, b"a" * 100)

            illust = Illust(10, [img1, vid, img2, anim], Caption({"text": "mixed"}))
            with patch.object(
                bot_module, "resize_image_for_telegram", side_effect=lambda p: p
            ):
                await bot.send_media(illust, chat_id=123)

            bot.send_media_group.assert_awaited_once()
            media_arg = bot.send_media_group.await_args.args[1]
            assert [type(m) for m in media_arg] == [
                InputMediaPhoto,
                InputMediaVideo,
                InputMediaPhoto,
                InputMediaVideo,
            ]
            assert media_arg[0].caption == "text: mixed\n"
            assert media_arg[1].supports_streaming is True
            assert media_arg[1].duration == expected_duration

    async def test_splitting_groups_by_size_and_count(self):
        two_videos = 2
        with tempfile.TemporaryDirectory() as tmpdir:
            # Two 30MB videos -> two single-video sends (never 1-item send_media_group)
            bot = _make_bot()
            v1 = _make_video(tmpdir, "v1.mp4", data=b"1")
            v2 = _make_video(tmpdir, "v2.mp4", data=b"2")

            thirty_mb = 30 * 1024 * 1024
            with patch.object(
                bot_module,
                "prepare_video_for_telegram",
                AsyncMock(
                    side_effect=[
                        PreparedVideo(Path(v1.path), thirty_mb, 1280, 720),
                        PreparedVideo(Path(v2.path), thirty_mb, 1280, 720),
                    ]
                ),
            ):
                await bot.send_media(
                    Illust(11, [v1, v2], Caption({"text": "two"})),
                    chat_id=123,
                )

            assert bot.send_video.await_count == two_videos
            bot.send_media_group.assert_not_awaited()

            # 10 photos + 1 video -> 1 group of 10 + 1 single video
            bot = _make_bot()
            imgs = [_make_image(tmpdir, f"p{i}.jpg") for i in range(10)]
            v_last = _make_video(tmpdir, "last.mp4", data=b"v" * 100)
            with patch.object(
                bot_module, "resize_image_for_telegram", side_effect=lambda p: p
            ):
                await bot.send_media(
                    Illust(12, [*imgs, v_last], Caption({"text": "eleven"})),
                    chat_id=123,
                )

            bot.send_media_group.assert_awaited_once()
            assert len(bot.send_media_group.await_args.args[1]) == TG_GROUP_NUMBER_LIMIT
            bot.send_video.assert_awaited_once()

    async def test_oversized_video_degrades_or_skips_gracefully(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            bot = _make_bot()
            fallback_file = Path(tmpdir, "v_tg_1.mp4")
            _write_bytes(fallback_file, b"small")
            v = Video(
                "v.mp4",
                "https://example.com/hd.mp4",
                variants=[
                    VideoVariant("https://example.com/hd.mp4", 1920, 1080, 5000),
                    VideoVariant("https://example.com/sd.mp4", 640, 360, 800),
                ],
                _local_dir=tmpdir,
            )
            _write_bytes(v.path, b"orig")

            with patch.object(
                bot_module,
                "prepare_video_for_telegram",
                AsyncMock(return_value=PreparedVideo(fallback_file, 1024, 640, 360)),
            ):
                await bot.send_media(
                    Illust(13, [v], Caption({"text": "degraded"})),
                    chat_id=123,
                )

            bot.send_video.assert_awaited_once()
            assert bot.send_video.await_args.args[1].path == fallback_file

            # Mixed [Image, HugeVideo] where video has no fallback -> still sends Image
            bot = _make_bot()
            img = _make_image(tmpdir, "ok.jpg")
            huge = _make_video(tmpdir, "huge.mp4", data=b"h")
            with (
                patch.object(
                    bot_module, "resize_image_for_telegram", side_effect=lambda p: p
                ),
                patch.object(
                    bot_module,
                    "prepare_video_for_telegram",
                    AsyncMock(return_value=None),
                ),
            ):
                await bot.send_media(
                    Illust(14, [img, huge], Caption({"text": "partial"})),
                    chat_id=123,
                )

            bot.send_photo.assert_awaited_once()
            bot.send_message.assert_not_awaited()

            # Single HugeVideo with no fallback -> sends text fallback without raising
            bot = _make_bot()
            with patch.object(
                bot_module,
                "prepare_video_for_telegram",
                AsyncMock(return_value=None),
            ):
                await bot.send_media(
                    Illust(15, [huge], Caption({"text": "too big"})),
                    chat_id=123,
                )

            bot.send_message.assert_awaited_once()
            assert "50MB" in bot.send_message.await_args.args[1]
            assert TG_GROUP_SIZE_LIMIT == 50 * 1024 * 1024

    async def test_send_to_gallery_forwarding_rules(self):
        urls = ["https://x.com/user/status/1"]
        img = Image("1.jpg", "https://example.com/1.jpg")
        vid = Video("2.mp4", "https://example.com/2.mp4")
        anim = Animation("3.mp4", "https://example.com/3.mp4")
        doc = File("doc.json")

        for illust, expected_action in [
            (Illust(1, [img]), "forward"),
            (Illust(2, [vid]), "send_illust"),
            (Illust(3, [anim]), "send_illust"),
            (Illust(4, [img, vid]), "send_illust"),
            (Illust(5, [doc]), "send_message"),
        ]:
            bot = _make_bot()
            bot.send_illust = AsyncMock()
            message = SimpleNamespace(
                forward_origin=object(),
                photo=[object()],
                forward=AsyncMock(),
            )
            with patch.object(bot_module.config, "GALLERY_ID", -1001):
                await bot.send_to_gallery(urls, illust, message)

            if expected_action == "forward":
                message.forward.assert_awaited_once_with(-1001)
                bot.send_illust.assert_not_awaited()
                bot.send_message.assert_not_awaited()
            elif expected_action == "send_illust":
                bot.send_illust.assert_awaited_once()
                message.forward.assert_not_awaited()
                bot.send_message.assert_not_awaited()
            else:
                bot.send_message.assert_awaited_once_with(-1001, urls[0])
                message.forward.assert_not_awaited()
                bot.send_illust.assert_not_awaited()
