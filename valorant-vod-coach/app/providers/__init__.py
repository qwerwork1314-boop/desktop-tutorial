from __future__ import annotations

from ..config import Settings
from .base import Provider
from .gemini import GeminiProvider
from .minimax import MiniMaxProvider
from .mock import MockProvider

PROVIDERS: dict[str, type[Provider]] = {
    "mock": MockProvider,
    "gemini": GeminiProvider,
    "minimax": MiniMaxProvider,
}


def get_provider(name: str, settings: Settings) -> Provider:
    cls = PROVIDERS.get(name)
    if cls is None:
        raise KeyError(name)
    return cls(settings)
