from dataclasses import dataclass, field

from aiogram.types import InlineKeyboardMarkup


@dataclass(frozen=True)
class MenuContext:
    site: str
    source_index: int
    capabilities: dict
    preferences: dict = field(default_factory=dict)
    state: dict = field(default_factory=dict)
    source_catalog: dict = field(default_factory=dict)


@dataclass(frozen=True)
class MenuScreen:
    text: str
    keyboard: InlineKeyboardMarkup


@dataclass(frozen=True)
class MenuDecision:
    action: str
    screen: MenuScreen | None = None
    updates: dict = field(default_factory=dict)
    filters: dict | None = None
    error: str = ""
