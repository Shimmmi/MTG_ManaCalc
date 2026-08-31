from app.bot.handlers import help_text
from app.bot.keyboards import main_menu


def test_default_help_hides_manabase_builder():
    text = help_text(None)
    assert "/simulate" in text
    assert "/analyze" in text
    assert "/adjust" not in text
    assert "/byd" not in text
    assert "/lands" not in text


def test_default_menu_hides_builder_buttons():
    markup = main_menu(False)
    labels = [btn.text for row in markup.keyboard for btn in row]
    assert "/simulate" in labels
    assert "/analyze" in labels
    assert "/adjust" not in labels
    assert "/byd" not in labels
