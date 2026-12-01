"""Keyword search for the lists. Every word typed has to match, each in at least one of the searched fields, so a
full name ("Ann Lee"), a name with a job ("Ann Manager") or a word and an email can be typed in any order."""

from collections.abc import Callable

from django.db.models import Q


def normalize(keyword: str | None) -> str:
    """The words with single spaces: a pasted tab, a leading or a doubled space no longer hides every result."""
    return " ".join((keyword or "").split())


def each_word(keyword: str, per_word: Callable[[str], Q]) -> Q:
    """AND of `per_word(word)` over the words of the keyword (everything matches when there are none)."""
    query = Q()
    for word in normalize(keyword).split():
        query &= per_word(word)
    return query


def words_match(keyword: str, *fields: str) -> Q:
    """Every word of the keyword is contained in at least one of the fields."""

    def one(word: str) -> Q:
        either = Q()
        for field in fields:
            either |= Q(**{f"{field}__icontains": word})
        return either

    return each_word(keyword, one)
