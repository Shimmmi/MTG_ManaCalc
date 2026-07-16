# Card intelligence (Markdown export)

После `/analyze_card` и `/analyze_set` бот пишет сюда читаемые копии анализа **параллельно с SQLite** (`card_intelligence`).

Уже проанализированные сеты (без повторного AI):

```text
/export_intel_md          # все сеты из БД
/export_intel_md TMT      # один сет
```

## Layout

```text
docs/card_intelligence/
  README.md
  _index.md          # все сеты
  TMT/
    _index.md
    some-card-name.md
```

- Один файл = одна карта; повторный анализ перезаписывает файл.
- Каталог = premiere `set_code` из Standard catalog (`_unknown`, если кода нет).
- Путь настраивается: `CARD_INTEL_DOCS_DIR` (по умолчанию эта папка).

## Что внутри файла

Roles / archetypes / provides / needs / synergy / anti с весами (`w`), effective MV, notes на русском, модель и время анализа.

Источник истины для бота — БД; эти MD — для ручного ревью и git history.
