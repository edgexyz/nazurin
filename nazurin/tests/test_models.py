import asyncio
import os
import tempfile
import unittest
from http import HTTPStatus
from pathlib import Path
from unittest.mock import patch

from nazurin.models import Animation, File, Illust, Image, Video, VideoVariant
from nazurin.sites.telegraph.api import TelegraphPage
from nazurin.sites.telegraph.models import TelegraphIllust
from nazurin.utils.helpers import PreparedVideo, prepare_video_for_telegram


def _write_bytes(path: str | os.PathLike, data: bytes) -> None:
    Path(path).write_bytes(data)


def _read_bytes(path: str | os.PathLike) -> bytes:
    return Path(path).read_bytes()


def _path_exists(path: str | os.PathLike) -> bool:
    return Path(path).exists()


class _FakeHeadResponse:
    def __init__(
        self,
        status: int = HTTPStatus.OK,
        content_length: int | None = None,
    ):
        self.ok = status < HTTPStatus.BAD_REQUEST
        self.status = status
        self.headers = {}
        if content_length is not None:
            self.headers["Content-Length"] = str(content_length)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False


class _FakeRequestSession:
    def __init__(
        self,
        head_sizes: dict[str, int | None],
        payload_sizes: dict[str, int],
    ):
        self.head_sizes = head_sizes
        self.payload_sizes = payload_sizes
        self.head_calls: list[str] = []
        self.download_calls: list[str] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    def head(self, url: str):
        self.head_calls.append(url)
        return _FakeHeadResponse(content_length=self.head_sizes.get(url))

    async def download(self, url: str, destination: str | os.PathLike):
        self.download_calls.append(url)
        size = self.payload_sizes[url]
        _write_bytes(destination, b"x" * size)


class TestIllustModels(unittest.TestCase):
    def test_illust_media_properties_across_combinations(self):
        img1 = Image("1.jpg", "https://example.com/1.jpg")
        img2 = Image("2.jpg", "https://example.com/2.jpg")
        vid = Video("3.mp4", "https://example.com/3.mp4")
        anim = Animation("4.mp4", "https://example.com/4.mp4")
        doc = File("meta.json")

        empty = Illust(1, [])
        assert empty.all_files == []
        assert empty.media == []
        assert empty.images == []
        assert not empty.has_media()
        assert not empty.has_image()
        assert not empty.has_multiple_images()
        assert not empty.is_single_image()

        only_doc = Illust(2, [doc])
        assert only_doc.all_files == [doc]
        assert only_doc.media == []
        assert not only_doc.has_media()
        assert not only_doc.is_single_image()

        single_img = Illust(3, [img1, doc])
        assert single_img.media == [img1]
        assert single_img.images == [img1]
        assert single_img.has_media()
        assert single_img.has_image()
        assert not single_img.has_multiple_images()
        assert single_img.is_single_image()

        single_vid = Illust(4, [vid])
        assert single_vid.media == [vid]
        assert single_vid.images == []
        assert single_vid.has_media()
        assert not single_vid.has_image()
        assert not single_vid.is_single_image()

        single_anim = Illust(5, [anim, doc])
        assert single_anim.media == [anim]
        assert single_anim.has_media()
        assert not single_anim.has_image()
        assert not single_anim.is_single_image()

        mixed = Illust(6, [img1, vid, anim, img2, doc])
        assert mixed.all_files == [img1, vid, anim, img2, doc]
        assert mixed.media == [img1, vid, anim, img2]
        assert mixed.images == [img1, img2]
        assert mixed.has_media()
        assert mixed.has_image()
        assert mixed.has_multiple_images()
        assert not mixed.is_single_image()

    def test_telegraph_illust_files_and_reset(self):
        raw_response = {
            "ok": True,
            "result": {
                "path": "Test-Page-01-01",
                "url": "https://telegra.ph/Test-Page-01-01",
                "title": "Test Page",
                "description": "Desc",
                "author_name": "Author",
                "content": [],
            },
        }
        page = TelegraphPage(
            path="Test-Page-01-01",
            url="https://telegra.ph/Test-Page-01-01",
            title="Test Page",
            description="Desc",
            author_name="Author",
            author_url=None,
            views=1,
            content=[],
        )
        illust = TelegraphIllust(raw_response, page, page.url, "Telegraph/Test")
        assert illust.files == [illust.article_file, illust.page_file]
        assert illust.all_files == [illust.article_file, illust.page_file]
        assert not illust.has_media()

        img = Image("001.jpg", "https://telegra.ph/file/1.jpg")
        illust.files = [img, illust.article_file, illust.page_file]
        assert illust.media == [img]
        assert illust.images == [img]
        assert illust.is_single_image()

        asyncio.run(illust._reset_workspace())
        assert illust.files == [illust.article_file, illust.page_file]
        assert illust.media == []


class TestVideoPrepareForTelegram(unittest.IsolatedAsyncioTestCase):
    async def test_fits_directly_without_network(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            video = Video(
                "clip.mp4",
                "https://video.twimg.com/clip_hd.mp4",
                width=1280,
                height=720,
                _local_dir=tmpdir,
            )
            _write_bytes(video.path, b"a" * 100)

            with patch("nazurin.utils.helpers.Request") as mock_request:
                prepared = await prepare_video_for_telegram(video, max_size=1024)

            mock_request.assert_not_called()
            assert prepared == PreparedVideo(Path(video.path), 100, 1280, 720)

    async def test_oversized_falls_back_via_head_and_preserves_original(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            hd = VideoVariant("https://video.twimg.com/hd.mp4", 1920, 1080, 5000)
            md = VideoVariant("https://video.twimg.com/md.mp4", 1280, 720, 2000)
            sd = VideoVariant("https://video.twimg.com/sd.mp4", 640, 360, 800)
            video = Video(
                "clip.mp4",
                hd.url,
                width=1920,
                height=1080,
                variants=[hd, md, sd],
                _local_dir=tmpdir,
            )
            original_bytes = b"orig" * 50  # 200 bytes
            _write_bytes(video.path, original_bytes)

            session = _FakeRequestSession(
                head_sizes={md.url: 150, sd.url: 80},
                payload_sizes={sd.url: 80},
            )
            with patch("nazurin.utils.helpers.Request", return_value=session):
                prepared = await prepare_video_for_telegram(video, max_size=100)

            assert prepared is not None
            assert prepared.path != Path(video.path)
            assert _path_exists(prepared.path)
            assert (prepared.width, prepared.height, prepared.size) == (640, 360, 80)
            # Original file untouched for Storage
            assert _read_bytes(video.path) == original_bytes
            # Skipped md.mp4 download because HEAD reported 150 > 100
            assert session.head_calls == [md.url, sd.url]
            assert session.download_calls == [sd.url]

    async def test_all_variants_oversized_returns_none(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            hd = VideoVariant("https://video.twimg.com/hd.mp4", 1920, 1080, 5000)
            sd = VideoVariant("https://video.twimg.com/sd.mp4", 640, 360, 800)
            video = Video(
                "clip.mp4",
                hd.url,
                width=1920,
                height=1080,
                variants=[hd, sd],
                _local_dir=tmpdir,
            )
            _write_bytes(video.path, b"a" * 300)

            fallback_file = Path(video.local_dir, "clip_tg_1.mp4")

            session = _FakeRequestSession(
                head_sizes={sd.url: None},
                payload_sizes={sd.url: 200},
            )
            with patch("nazurin.utils.helpers.Request", return_value=session):
                prepared = await prepare_video_for_telegram(video, max_size=100)

            assert prepared is None
            assert not _path_exists(fallback_file)
