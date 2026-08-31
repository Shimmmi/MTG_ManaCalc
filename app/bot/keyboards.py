from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, KeyboardButton


def archetype_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Aggro", callback_data="arch:aggro"),
                InlineKeyboardButton(text="Midrange", callback_data="arch:midrange"),
            ],
            [
                InlineKeyboardButton(text="Control", callback_data="arch:control"),
                InlineKeyboardButton(text="Ramp", callback_data="arch:ramp"),
            ],
            [InlineKeyboardButton(text="Keep auto", callback_data="arch:keep")],
        ]
    )


def simulate_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="OTP · 5k (ход 1-м)", callback_data="sim:otp:5000"),
                InlineKeyboardButton(text="OTD · 5k (ход 2-м)", callback_data="sim:otd:5000"),
            ],
            [
                InlineKeyboardButton(text="OTP · 10k (ход 1-м)", callback_data="sim:otp:10000"),
                InlineKeyboardButton(text="OTD · 10k (ход 2-м)", callback_data="sim:otd:10000"),
            ],
        ]
    )


def simulate_result_keyboard(*, ai_enabled: bool = False) -> InlineKeyboardMarkup | None:
    if not ai_enabled:
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="ИИ-разбор симуляции", callback_data="simai:go")]
        ]
    )


def adjust_keyboard(*, ai_enabled: bool = False) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="Применить", callback_data="adj:apply"),
            InlineKeyboardButton(text="Собрать с нуля", callback_data="adj:rewrite"),
        ],
        [
            InlineKeyboardButton(text="Экспорт Arena", callback_data="adj:export"),
        ],
    ]
    if ai_enabled:
        rows.append(
            [
                InlineKeyboardButton(text="AI-разбор", callback_data="adj:ai"),
                InlineKeyboardButton(text="Модель…", callback_data="adj:model"),
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def ai_advice_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Принять", callback_data="aiadv:accept"),
                InlineKeyboardButton(text="Отклонить", callback_data="aiadv:reject"),
            ]
        ]
    )


def analyze_mode_keyboard(*, show_set: bool = False) -> InlineKeyboardMarkup:
    row = [InlineKeyboardButton(text="Колода", callback_data="anlz:deck")]
    if show_set:
        row.append(InlineKeyboardButton(text="Сет", callback_data="anlz:set"))
    return InlineKeyboardMarkup(inline_keyboard=[row])


def model_picker_keyboard(models: list[str]) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=m[:40], callback_data=f"model:{i}")]
        for i, m in enumerate(models[:8])
    ]
    rows.append([InlineKeyboardButton(text="← Назад", callback_data="adj:back")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def main_menu(manabase_builder: bool = False) -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="/analyze"), KeyboardButton(text="/simulate")],
    ]
    if manabase_builder:
        rows.append([KeyboardButton(text="/adjust"), KeyboardButton(text="/byd")])
    rows.append([KeyboardButton(text="/export"), KeyboardButton(text="/help")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def sync_cards_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Синхронизировать каталог",
                    callback_data="sync:cards",
                )
            ]
        ]
    )


SET_PICKER_PAGE_SIZE = 24


def set_picker_keyboard(
    set_codes: list[str], *, page: int = 0
) -> InlineKeyboardMarkup:
    total = len(set_codes)
    pages = max(1, (total + SET_PICKER_PAGE_SIZE - 1) // SET_PICKER_PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    chunk = set_codes[page * SET_PICKER_PAGE_SIZE : (page + 1) * SET_PICKER_PAGE_SIZE]

    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for code in chunk:
        row.append(InlineKeyboardButton(text=code, callback_data=f"aset:{code}"))
        if len(row) == 4:
            rows.append(row)
            row = []
    if row:
        rows.append(row)

    if pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(
                InlineKeyboardButton(text="←", callback_data=f"asetpage:{page - 1}")
            )
        nav.append(
            InlineKeyboardButton(
                text=f"{page + 1}/{pages}", callback_data="asetpage:noop"
            )
        )
        if page < pages - 1:
            nav.append(
                InlineKeyboardButton(text="→", callback_data=f"asetpage:{page + 1}")
            )
        rows.append(nav)

    return InlineKeyboardMarkup(inline_keyboard=rows)


def reasoning_model_keyboard(models: list[str]) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=m[:40], callback_data=f"rmodel:{i}")]
        for i, m in enumerate(models[:6])
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)
