"""URL slug helpers for catalogue entities."""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

_NON_ALNUM = re.compile(r"[^a-z0-9]+")


class Slugged(Protocol):
    """A model with the `id` and `slug` columns looked up here."""

    id: Any
    slug: Any


def slugify(value: str, *, max_length: int = 80, fallback: str = "item") -> str:
    """Lowercase ASCII slug. Non-Latin titles fall back to `fallback` instead of an empty slug."""
    normalised = unicodedata.normalize("NFKD", value)
    ascii_text = normalised.encode("ascii", "ignore").decode("ascii").lower()
    slug = _NON_ALNUM.sub("-", ascii_text).strip("-")
    if len(slug) > max_length:
        slug = slug[:max_length].rstrip("-")
    return slug or fallback


async def unique_slug[Model: Slugged](
    session: AsyncSession,
    model: type[Model],
    base: str,
    *,
    max_length: int = 80,
) -> str:
    """Return `base` or `base-2`, `base-3`, ... until it is not taken in `model`'s slug column."""
    candidate = base
    suffix = 2
    while True:
        existing = await session.scalar(select(model.id).where(model.slug == candidate).limit(1))
        if existing is None:
            return candidate
        tail = f"-{suffix}"
        candidate = f"{base[: max_length - len(tail)].rstrip('-')}{tail}"
        suffix += 1
