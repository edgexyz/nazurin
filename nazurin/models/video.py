from dataclasses import dataclass, field

from .file import File


@dataclass
class VideoVariant:
    url: str
    width: int = 0
    height: int = 0
    bitrate: int = 0


@dataclass
class Video(File):
    thumbnail: str | None = None
    width: int = 0
    height: int = 0
    duration: int = 0
    variants: list[VideoVariant] = field(default_factory=list, repr=False)
