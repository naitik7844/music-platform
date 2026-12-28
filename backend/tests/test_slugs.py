import pytest

from app.catalogue.slugs import slugify


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Test Tone", "test-tone"),
        ("Frédéric Chopin", "frederic-chopin"),
        ("  Hello,   World!!  ", "hello-world"),
        ("Already-slugged 2", "already-slugged-2"),
        ("AC/DC Live", "ac-dc-live"),
        ("", "item"),
        ("!!!", "item"),
        ("日本語のタイトル", "item"),
    ],
)
def test_slugify(value: str, expected: str) -> None:
    assert slugify(value) == expected


def test_slugify_respects_max_length_and_trimmed_hyphens() -> None:
    slug = slugify("word " * 40, max_length=20)

    assert len(slug) <= 20
    assert not slug.endswith("-")
    assert slug == "word-word-word-word"


def test_slugify_uses_custom_fallback() -> None:
    assert slugify("???", fallback="track") == "track"
