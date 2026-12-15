import copy
import unittest
from unittest.mock import AsyncMock, patch

import pytest

from nazurin.models import Animation, Image, Video
from nazurin.sites.twitter.api.base import BaseAPI
from nazurin.sites.twitter.api.syndication import SyndicationAPI
from nazurin.sites.twitter.api.web import WebAPI
from nazurin.utils.exceptions import NazurinError


def _make_base_tweet(tweet_id: str = "2124095495329251535") -> dict:
    return {
        "id_str": tweet_id,
        "created_at": "2026-11-21T11:00:04+00:00",
        "text": "Mixed media test",
        "user": {
            "id_str": "1643879629059661824",
            "name": "Test User",
            "screen_name": "testuser",
        },
    }


def _photo_item(media_id: str, width: int = 1440, height: int = 1080) -> dict:
    return {
        "type": "photo",
        "media_url_https": f"https://pbs.twimg.com/media/{media_id}.jpg",
        "original_info": {"width": width, "height": height},
    }


def _video_item(
    video_id: str,
    duration_millis: int = 60994,
    *,
    include_bitrate: bool = True,
) -> dict:
    variants = [
        {
            "content_type": "application/x-mpegURL",
            "url": f"https://video.twimg.com/amplify_video/{video_id}/pl/master.m3u8",
        },
        {
            "content_type": "video/mp4",
            "url": f"https://video.twimg.com/amplify_video/{video_id}/vid/avc1/640x360/low.mp4?tag=14",
            **({"bitrate": 832000} if include_bitrate else {}),
        },
        {
            "content_type": "video/mp4",
            "url": f"https://video.twimg.com/amplify_video/{video_id}/vid/avc1/1280x720/high.mp4?tag=14",
            **({"bitrate": 2176000} if include_bitrate else {}),
        },
    ]
    return {
        "type": "video",
        "media_url_https": f"https://pbs.twimg.com/amplify_video_thumb/{video_id}/img/thumb.jpg",
        "original_info": {"width": 1920, "height": 1080},
        "video_info": {
            "aspect_ratio": [16, 9],
            "duration_millis": duration_millis,
            "variants": variants,
        },
    }


def _gif_item(gif_id: str) -> dict:
    return {
        "type": "animated_gif",
        "media_url_https": f"https://pbs.twimg.com/tweet_video_thumb/{gif_id}.jpg",
        "original_info": {"width": 1012, "height": 1012},
        "video_info": {
            "aspect_ratio": [1, 1],
            "variants": [
                {
                    "bitrate": 0,
                    "content_type": "video/mp4",
                    "url": f"https://video.twimg.com/tweet_video/{gif_id}.mp4",
                },
            ],
        },
    }


class TestTwitterParsing(unittest.IsolatedAsyncioTestCase):
    def test_parse_mixed_media_preserves_order_and_metadata(self):
        tweet = _make_base_tweet()
        media_items = [
            _photo_item("IMG0"),
            _video_item("VID1", duration_millis=60994),
            _gif_item("GIF2"),
            _photo_item("IMG3", width=1080, height=1440),
        ]

        parsed = BaseAPI.parse_media(tweet, media_items)
        assert [type(item) for item in parsed] == [Image, Video, Animation, Image]
        assert not isinstance(parsed[1], Animation)
        for idx, item in enumerate(parsed):
            assert f"2124095495329251535_{idx}" in item.name

        video = parsed[1]
        assert isinstance(video, Video)
        assert video.url.endswith("high.mp4?tag=14")
        assert (video.width, video.height, video.duration) == (1280, 720, 61)
        assert [v.bitrate for v in video.variants] == [2176000, 832000]

        gif = parsed[2]
        assert isinstance(gif, Animation)
        assert (gif.width, gif.height, gif.duration) == (1012, 1012, 0)

    def test_parse_multiple_videos_distinct_filenames(self):
        tweet = _make_base_tweet("3000000000000000000")
        media_items = [_video_item("V0"), _video_item("V1"), _video_item("V2")]
        video_count = 3

        parsed = BaseAPI.parse_media(tweet, media_items)
        assert len(parsed) == video_count
        assert all(type(item) is Video for item in parsed)
        assert len({item.name for item in parsed}) == video_count
        for idx, item in enumerate(parsed):
            assert f"3000000000000000000_{idx}" in item.name

    def test_parse_video_missing_bitrate_key(self):
        tweet = _make_base_tweet()
        media_items = [_video_item("NOBIT", include_bitrate=False)]
        parsed = BaseAPI.parse_media(tweet, media_items)
        assert len(parsed) == 1
        assert isinstance(parsed[0], Video)
        assert parsed[0].variants[0].bitrate == 0

    def test_parse_empty_media_raises(self):
        tweet = _make_base_tweet()
        with pytest.raises(NazurinError):
            BaseAPI.parse_media(tweet, [])

    async def test_web_and_syndication_fetch_consistency_and_no_eager_download(self):
        media_items = [
            _photo_item("P0"),
            _video_item("V1"),
            _video_item("V2"),
            _gif_item("G3"),
        ]
        web_tweet = {
            **_make_base_tweet(),
            "extended_entities": {"media": copy.deepcopy(media_items)},
        }
        syndication_tweet = {
            **_make_base_tweet(),
            "mediaDetails": copy.deepcopy(media_items),
            "video": {"contentType": "media_entity"},
        }

        web_api = WebAPI()
        synd_api = SyndicationAPI()

        with (
            patch.object(
                web_api,
                "tweet_result_by_rest_id",
                new=AsyncMock(return_value=web_tweet),
            ),
            patch.object(
                synd_api,
                "get_tweet",
                new=AsyncMock(return_value=syndication_tweet),
            ),
            patch("nazurin.models.file.File.download", new=AsyncMock()) as mock_dl,
        ):
            illust_web = await web_api.fetch(2124095495329251535)
            illust_synd = await synd_api.fetch(2124095495329251535)

        mock_dl.assert_not_called()
        assert [type(item) for item in illust_web.media] == [
            Image,
            Video,
            Video,
            Animation,
        ]
        illust_web.metadata = illust_synd.metadata = None
        assert illust_web == illust_synd
