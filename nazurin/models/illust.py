from dataclasses import dataclass, field

from nazurin.config import MAX_PARALLEL_DOWNLOAD
from nazurin.utils import Request
from nazurin.utils.helpers import run_in_pool
from nazurin.utils.network import NazurinRequestSession

from .caption import Caption
from .file import File
from .image import Image
from .video import Video

Media = Image | Video


@dataclass
class Illust:
    id: int | str
    files: list[File] = field(default_factory=list)
    caption: Caption = field(default_factory=Caption)
    metadata: dict = field(default_factory=dict)

    @property
    def all_files(self) -> list[File]:
        return self.files

    @property
    def media(self) -> list[Media]:
        return [file for file in self.files if isinstance(file, (Image, Video))]

    @property
    def images(self) -> list[Image]:
        return [file for file in self.files if isinstance(file, Image)]

    def has_media(self) -> bool:
        return len(self.media) != 0

    def has_image(self) -> bool:
        return len(self.images) != 0

    def has_multiple_images(self) -> bool:
        return len(self.images) > 1

    def is_single_image(self) -> bool:
        media = self.media
        return len(media) == 1 and isinstance(media[0], Image)

    async def download(
        self,
        *,
        request_class: type[NazurinRequestSession] = Request,
        **kwargs,
    ):
        async with request_class(**kwargs) as session:
            files = filter(lambda file: file.url, self.all_files)
            tasks = [file.download(session) for file in files]
            await run_in_pool(tasks, MAX_PARALLEL_DOWNLOAD)
