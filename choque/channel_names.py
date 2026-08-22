from __future__ import annotations

import re
import unicodedata

CHANNEL_EMOJI_SEPARATOR = "・"
# Nunca copie o glifo invisível de documentação/chat: ele é sempre gerado pelo codepoint.
DISCORD_INVISIBLE_SPACE = chr(0x3164)
DISCORD_INVISIBLE_SPACE_FALLBACK = chr(0x2800)
CHANNEL_SEPARATOR = DISCORD_INVISIBLE_SPACE
CHANNEL_SEPARATOR_FALLBACK = DISCORD_INVISIBLE_SPACE_FALLBACK

_ITALIC_UPPER = {chr(ord("A") + index): chr(0x1D434 + index) for index in range(26)}
_ITALIC_LOWER = {chr(ord("a") + index): chr(0x1D44E + index) for index in range(26)}
_ITALIC_LOWER["h"] = "ℎ"
_ITALIC_LOWER["i"] = "𝑖"
_ITALIC_LOWER["j"] = "𝑗"
_ITALIC_TRANSLATION = str.maketrans({**_ITALIC_UPPER, **_ITALIC_LOWER})

_MONOSPACE_TRANSLATION = str.maketrans(
    {
        **{chr(ord("A") + index): chr(0x1D670 + index) for index in range(26)},
        **{chr(ord("a") + index): chr(0x1D68A + index) for index in range(26)},
        **{chr(ord("0") + index): chr(0x1D7F6 + index) for index in range(10)},
    }
)


def normalize_channel_label(value: str) -> str:
    """Normaliza um rótulo humano antes de aplicar a identidade visual."""
    decomposed = unicodedata.normalize("NFKD", value)
    without_accents = "".join(
        character for character in decomposed if not unicodedata.combining(character)
    )
    words = re.sub(r"[-_|]+", " ", without_accents)
    words = re.sub(r"\s+", " ", words).strip().lower()
    return words[:1].upper() + words[1:] if words else ""


def format_channel_name(value: str, emoji: str | None = None) -> str:
    """Retorna o nome oficial de canal, sem usar o nome visual como identificador."""
    normalized = normalize_channel_label(value)
    if not normalized:
        raise ValueError("O nome do canal não pode ficar vazio após a normalização.")
    styled = normalized.translate(_ITALIC_TRANSLATION).replace(" ", CHANNEL_SEPARATOR)
    return f"{emoji}{CHANNEL_EMOJI_SEPARATOR}{styled}" if emoji else styled


def format_category_name(order: int, value: str) -> str:
    """Mantém categorias no padrão monoespaçado já escolhido para a guild."""
    normalized = normalize_channel_label(value).upper()
    return f"{order:02d}{CHANNEL_EMOJI_SEPARATOR}{normalized}".translate(_MONOSPACE_TRANSLATION)
