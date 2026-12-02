"""Searching, filtering and sorting media items (pure functions, no Qt)."""

from __future__ import annotations

import enum
from collections.abc import Iterable
from dataclasses import dataclass

from creative_studio.core.media import MediaItem, MediaStatus, MediaType

UNCATEGORIZED = "\0uncategorized"  # sentinel for "items without a category"


class SortKey(enum.Enum):
    NAME = "Name"
    DATE_ADDED = "Date added"
    SIZE = "File size"
    DURATION = "Duration"
    TYPE = "Type"
    RESOLUTION = "Resolution"


@dataclass(frozen=True)
class MediaFilter:
    text: str = ""
    media_type: MediaType | None = None
    category: str | None = None         # None = any; UNCATEGORIZED = only uncategorised
    problems_only: bool = False         # missing or changed files

    def matches(self, item: MediaItem) -> bool:
        if self.media_type is not None and item.media_type is not self.media_type:
            return False
        if self.category is not None:
            wanted = "" if self.category == UNCATEGORIZED else self.category
            if item.category != wanted:
                return False
        if self.problems_only and item.status not in (MediaStatus.MISSING, MediaStatus.CHANGED):
            return False
        if self.text:
            haystack = f"{item.filename} {item.category} {item.media_type.value}".casefold()
            return all(word in haystack for word in self.text.casefold().split())
        return True


def _sort_value(item: MediaItem, key: SortKey):
    name = item.filename.casefold()
    if key is SortKey.NAME:
        return (name,)
    if key is SortKey.DATE_ADDED:
        return (item.added_at, name)
    if key is SortKey.SIZE:
        return (item.file_size, name)
    if key is SortKey.DURATION:
        return (item.info.duration or 0.0, name)
    if key is SortKey.TYPE:
        return (item.media_type.value, name)
    if key is SortKey.RESOLUTION:
        return ((item.info.width or 0) * (item.info.height or 0), name)
    raise ValueError(key)


def query(
    items: Iterable[MediaItem],
    media_filter: MediaFilter = MediaFilter(),
    sort_key: SortKey = SortKey.NAME,
    descending: bool = False,
) -> list[MediaItem]:
    selected = [i for i in items if media_filter.matches(i)]
    selected.sort(key=lambda i: _sort_value(i, sort_key), reverse=descending)
    return selected
