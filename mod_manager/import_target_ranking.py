from __future__ import annotations

from pathlib import Path


def words(value: str) -> frozenset[str]:
    result = []
    current = []
    for character in value.casefold():
        if character.isalnum():
            current.append(character)
        elif current:
            result.append("".join(current))
            current.clear()
    if current:
        result.append("".join(current))
    return frozenset(result)


def incoming_words(name: str, *, is_directory: bool) -> frozenset[str]:
    return words(name if is_directory else Path(name).stem)


def search_words(query: str) -> frozenset[str]:
    return words(query.strip())


def target_words(
    display_name: str, name: str, member_names: tuple[str, ...], *, is_directory: bool = False,
) -> frozenset[str]:
    result = set(words(display_name))
    result.update(words(name if is_directory else Path(name).stem))
    for member_name in member_names:
        result.update(words(Path(member_name).stem))
    return frozenset(result)


def shared_word_count(incoming: frozenset[str], target: frozenset[str]) -> int:
    return len(incoming.intersection(target))


def literal_match(query: str, fields: tuple[str, ...]) -> bool:
    normalized = query.casefold()
    return bool(normalized) and any(normalized in field.casefold() for field in fields)
