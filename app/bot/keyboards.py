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
                InlineKeyboardButton(text="OTP · 5k", callback_data="sim:otp:5000"),
                InlineKeyboardButton(text="OTD · 5k", callback_data="sim:otd:5000"),
            ],
            [
                InlineKeyboardButton(text="OTP · 10k", callback_data="sim:otp:10000"),
                InlineKeyboardButton(text="OTD · 10k", callback_data="sim:otd:10000"),
            ],
        ]
    )


def main_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="/analyze"), KeyboardButton(text="/simulate")],
            [KeyboardButton(text="/lands"), KeyboardButton(text="/help")],
        ],
        resize_keyboard=True,
    )
