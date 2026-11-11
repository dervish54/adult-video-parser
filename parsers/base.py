from dataclasses import dataclass, field


@dataclass
class Video:
    site: str
    file_url: str = ""
    page_url: str = ""
    preview_url: str = ""
    title: str = ""
    tags: list = field(default_factory=list)
    likes: int = 0
    date: str = ""
    categories: list = field(default_factory=list)
    width: int | None = None
    height: int | None = None
    tag_metadata_available: bool | None = None
    likes_metadata_available: bool | None = None
    is_landscape: bool | None = None
    views: int = 0
    duration: float | None = None
    username: str = ""
    views_metadata_available: bool | None = None
    downloads: int | None = None
    downloads_metadata_available: bool | None = None


@dataclass
class SearchResult:
    videos: list
    next_cursor: str = ""
    skip_reason: str = ""
    notes: list[str] = field(default_factory=list)


class BaseParser:
    site = ""

    async def search(self, tags: list[str], filters: dict, cursor: str = "") -> SearchResult:
        raise NotImplementedError

    async def fetch_catalog_tags(self) -> list[tuple[str, int | None, int]]:
        return []

    async def fetch_catalog_categories(self) -> list[tuple[str, int | None, int]]:
        return []
