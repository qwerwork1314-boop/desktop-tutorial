"""Minimal i18n: en-US and zh-TW only (by specification).

Catalogs are flat JSON key -> template maps using ``str.format`` placeholders.
A test enforces that both catalogs have identical keys and placeholders.
"""

from __future__ import annotations

import json
import string
from functools import cache
from importlib import resources

SUPPORTED_LOCALES: tuple[str, ...] = ("en-US", "zh-TW")
DEFAULT_LOCALE = "en-US"


@cache
def load_catalog(locale: str) -> dict[str, str]:
    if locale not in SUPPORTED_LOCALES:
        raise ValueError(f"unsupported locale {locale!r}; supported: {SUPPORTED_LOCALES}")
    data = resources.files(__package__).joinpath(f"{locale}.json").read_text(encoding="utf-8")
    catalog: dict[str, str] = json.loads(data)
    return catalog


def placeholders(template: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(template) if name}


class Translator:
    def __init__(self, locale: str = DEFAULT_LOCALE) -> None:
        self.set_locale(locale)

    def set_locale(self, locale: str) -> None:
        self._catalog = load_catalog(locale)
        self._fallback = load_catalog(DEFAULT_LOCALE)
        self.locale = locale

    def t(self, key: str, **kwargs: object) -> str:
        template = self._catalog.get(key) or self._fallback.get(key)
        if template is None:
            return key
        try:
            return template.format(**kwargs)
        except (KeyError, IndexError):
            return template
