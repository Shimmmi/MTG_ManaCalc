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


def model_picker_keyboard(models: list[str]) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=m[:40], callback_data=f"model:{i}")]
        for i, m in enumerate(models[:8])
    ]
    rows.append([InlineKeyboardButton(text="← Назад", callback_data="adj:back")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def main_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="/analyze"), KeyboardButton(text="/simulate")],
            [KeyboardButton(text="/adjust"), KeyboardButton(text="/byd")],
            [KeyboardButton(text="/export"), KeyboardButton(text="/help")],
        ],
        resize_keyboard=True,
    )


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


def set_picker_keyboard(set_codes: list[str]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for code in set_codes[:24]:
        row.append(InlineKeyboardButton(text=code, callback_data=f"aset:{code}"))
        if len(row) == 4:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def reasoning_model_keyboard(models: list[str]) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=m[:40], callback_data=f"rmodel:{i}")]
        for i, m in enumerate(models[:6])
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)
