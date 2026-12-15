import os
import re

from nazurin.models import Animation, Caption, Image, Video, VideoVariant
from nazurin.utils import logger
from nazurin.utils.exceptions import NazurinError
from nazurin.utils.helpers import fromisoformat

from ..config import DESTINATION, FILENAME

VIDEO_DIMENSION_PATTERN = re.compile(r"/(\d+)x(\d+)/")


class BaseAPI:
    @staticmethod
    def build_caption(tweet) -> Caption:
        return Caption(
            {
                "url": (
                    f"https://twitter.com/{tweet['user']['screen_name']}"
                    f"/status/{tweet['id_str']}"
                ),
                "author": f"{tweet['user']['name']} #{tweet['user']['screen_name']}",
                "text": tweet["text"],
            },
        )

    @staticmethod
    def parse_url(src: str) -> tuple[str, str, str]:
        """Get filename, original file url & thumbnail url of the original image

        eg:
        - src: 'https://pbs.twimg.com/media/DOhM30VVwAEpIHq.jpg'
        - return: 'DOhM30VVwAEpIHq.jpg',
            'https://pbs.twimg.com/media/DOhM30VVwAEpIHq?format=jpg&name=orig',
            'https://pbs.twimg.com/media/DOhM30VVwAEpIHq?format=jpg&name=large'

        Doc:
            https://developer.twitter.com/en/docs/tweets/data-dictionary/overview/entities-object
        """
        basename = os.path.basename(src)
        filename, extension = os.path.splitext(basename)
        url = "https://pbs.twimg.com/media/" + filename + "?format=" + extension[1:]
        return basename, (url + "&name=orig"), (url + "&name=large")

    @staticmethod
    def get_storage_dest(filename: str, tweet: dict, index: int = 0) -> tuple[str, str]:
        """
        Format destination and filename.
        """
        filename, extension = os.path.splitext(filename)
        created_at = fromisoformat(tweet["created_at"])
        context = {
            **tweet,
            # Original filename in twimg.com URL, without extension
            "filename": filename,
            # Photo index in a tweet
            "index": index,
            "created_at": created_at,
            "extension": extension,
        }
        return (
            DESTINATION.format_map(context),
            FILENAME.format_map(context) + extension,
        )

    @staticmethod
    def parse_media(tweet: dict, media_items: list[dict]) -> list[Image | Video]:
        media: list[Image | Video] = []
        for index, medium in enumerate(media_items):
            media_type = medium.get("type")
            if media_type == "photo":
                original_info = medium.get("original_info") or {}
                media.append(
                    BaseAPI.parse_photo(
                        tweet,
                        {
                            "url": medium["media_url_https"],
                            "width": original_info.get("width", 0),
                            "height": original_info.get("height", 0),
                        },
                        index,
                    ),
                )
            elif media_type in ("video", "animated_gif"):
                media.append(BaseAPI.parse_video(tweet, medium, index))
            else:
                logger.warning("Unsupported Twitter media type: {}", media_type)
        if not media:
            raise NazurinError("No media found.")
        return media

    @staticmethod
    def parse_video(tweet: dict, medium: dict, index: int = 0) -> Video:
        video_info = medium.get("video_info") or {}
        original_info = medium.get("original_info") or {}
        default_width = original_info.get("width", 0)
        default_height = original_info.get("height", 0)

        mp4_variants: list[VideoVariant] = []
        for variant in video_info.get("variants", []):
            if variant.get("content_type") != "video/mp4":
                continue
            url = variant.get("url")
            if not url:
                continue
            bitrate = variant.get("bitrate", 0)
            if match := VIDEO_DIMENSION_PATTERN.search(url):
                width, height = int(match.group(1)), int(match.group(2))
            else:
                width, height = default_width, default_height
            mp4_variants.append(
                VideoVariant(url=url, width=width, height=height, bitrate=bitrate),
            )

        if not mp4_variants:
            raise NazurinError("Failed to select best video variant.")

        mp4_variants.sort(key=lambda v: v.bitrate, reverse=True)
        best = mp4_variants[0]
        filename = os.path.basename(best.url.split("?")[0])
        destination, filename = BaseAPI.get_storage_dest(filename, tweet, index)
        duration_millis = video_info.get("duration_millis")
        duration = round(duration_millis / 1000) if duration_millis else 0
        thumbnail = medium.get("media_url_https")
        cls = Animation if medium.get("type") == "animated_gif" else Video
        return cls(
            filename,
            best.url,
            destination,
            thumbnail=thumbnail,
            width=best.width,
            height=best.height,
            duration=duration,
            variants=mp4_variants,
        )

    @staticmethod
    def parse_photo(tweet: dict, photo: dict, index: int):
        filename, url, thumbnail = BaseAPI.parse_url(photo["url"])
        destination, filename = BaseAPI.get_storage_dest(filename, tweet, index)
        return Image(
            filename,
            url,
            destination,
            thumbnail,
            width=photo["width"],
            height=photo["height"],
        )
