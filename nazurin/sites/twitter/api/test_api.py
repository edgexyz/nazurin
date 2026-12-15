import asyncio
import sys
import unittest

import pytest

from nazurin.models import Animation, Image, Video
from nazurin.utils.exceptions import NazurinError

from .syndication import SyndicationAPI
from .web import WebAPI

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


class TestAPI(unittest.IsolatedAsyncioTestCase):
    syndication = SyndicationAPI()
    web = WebAPI()

    async def test_tweet_single_image(self):
        status_id = "463440424141459456"
        illust1 = await self.syndication.fetch(status_id)
        image_count = 1
        assert len(illust1.images) == image_count
        assert illust1.metadata["id_str"] == status_id

        illust2 = await self.web.fetch(status_id)
        self.assert_api_consistency(illust1, illust2)

    async def test_tweet_multiple_images(self):
        status_id = "861627479294746624"
        illust1 = await self.syndication.fetch(status_id)
        image_count = 4
        assert len(illust1.images) == image_count
        assert illust1.metadata["id_str"] == status_id

        illust2 = await self.web.fetch(status_id)
        self.assert_api_consistency(illust1, illust2)

    async def test_tweet_gif(self):
        status_id = "1453655278419779597"
        illust1 = await self.syndication.fetch(status_id)
        assert len(illust1.media) == 1
        assert isinstance(illust1.media[0], Animation)
        assert illust1.metadata["id_str"] == status_id

        illust2 = await self.web.fetch(status_id)
        self.assert_api_consistency(illust1, illust2)

    async def test_tweet_mixed_media(self):
        status_id = "2124095495329251535"
        media_count = 4
        video_duration = 61
        video_width = 1280
        video_height = 720
        min_variants = 3

        illust1 = await self.syndication.fetch(status_id)
        assert len(illust1.media) == media_count
        assert [type(item) for item in illust1.media] == [Image, Image, Image, Video]
        assert not isinstance(illust1.media[3], Animation)
        assert len({item.name for item in illust1.media}) == media_count
        for idx, item in enumerate(illust1.media):
            assert f"{status_id}_{idx}" in item.name

        video = illust1.media[3]
        assert isinstance(video, Video)
        assert video.duration == video_duration
        assert video.width == video_width
        assert video.height == video_height
        assert len(video.variants) >= min_variants
        assert illust1.metadata["id_str"] == status_id

        illust2 = await self.web.fetch(status_id)
        self.assert_api_consistency(illust1, illust2)

    async def test_tweet_many_images(self):
        status_id = "2121000280766783907"
        media_count = 20
        illust1 = await self.syndication.fetch(status_id)
        assert len(illust1.media) == media_count
        assert all(isinstance(item, Image) for item in illust1.media)
        assert illust1.metadata["id_str"] == status_id

        illust2 = await self.web.fetch(status_id)
        self.assert_api_consistency(illust1, illust2)

    async def test_tweet_not_found(self):
        status_id = "0000000000000000000"
        with pytest.raises(NazurinError):
            await self.syndication.fetch(status_id)
        with pytest.raises(NazurinError):
            await self.web.fetch(status_id)

    def assert_api_consistency(self, result1, result2):
        # We don't care about metadata since different API has different schema
        result1.metadata = result2.metadata = None
        assert result1 == result2
