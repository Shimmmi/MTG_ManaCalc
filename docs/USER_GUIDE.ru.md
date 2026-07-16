# ManaCalc — инструкция по использованию

Telegram-бот: [**@Mtg_manacalc_bot**](https://t.me/Mtg_manacalc_bot)

Помогает оценить **mana base**, скорректировать земли и **собрать колоду вокруг карты** (Standard):

- кривая, pips, density источников, effective MV из card intelligence;
- симуляция land drop / castability;
- `/adjust` — хирургия манабазы;
- `/byd` — build your deck на базе AI-анализов карт в БД;
- `/export` — MTG Arena.

---

## Быстрый старт

1. `/analyze` — деклист текстом или файлом (**без свободного AI** после загрузки).
2. `/simulate` — OTP/OTD.
3. `/adjust` — правки земель → **Применить**.
4. Или `/byd Card Name` — собрать колоду вокруг карты.
5. `/export` — в Arena.

---

## Команды

| Команда | Что делает |
|---------|------------|
| `/analyze` | Загрузить деклист |
| `/simulate` | Симуляция |
| `/adjust` | Хирургия манабазы (+ rewrite / AI whitelist) |
| `/byd` | Собрать колоду вокруг карты (нужен card intel) |
| `/lands` | Добрать земли |
| `/export` | Arena |
| `/advice` | **Только локальные** tips (без AI-памяти о Standard) |
| `/analyze_card Name` | High-reasoning разбор одной карты → БД |
| `/help` / `/privacy` / `/delete_my_data` | Справка / данные |

**Админ** (`ADMIN_IDS`):

| Команда | Что делает |
|---------|------------|
| `/sync_cards` | Каталог всех `legal:standard` карт (Scryfall) |
| `/sync_lands` | Каталог земель |
| `/sync_meta` | Meta-ставки земель (Spicerack) |
| `/analyze_set` | High-reasoning анализ карт **по сету** (бюджет) |

---

## Почему нет AI сразу после `/analyze`

Модели «запоминают» старый Standard и предлагают rotated карты (например Shivan Reef).  
После загрузки — только детерминированный отчёт. AI для маны — в `/adjust` **из whitelist** легальных земель. AI для карт — в `/analyze_card` / `/analyze_set` с записью в БД.

---

## Card intelligence и `/byd`

1. Админ: `/sync_cards` → полный Standard catalog.
2. Админ: `/analyze_set` → выбрать сет и reasoning-модель → карты пишутся в `card_intelligence` (роли, needs/provides tags, **effective MV**, cost modifiers).
3. Или точечно: `/analyze_card Eddymurk Crab` — в БД попадёт, что карта часто стоит ~2, а не 7.
4. Пользователь: `/byd Eddymurk Crab` — детерминированная сборка по синергии + манабаза, только карты из catalog.

Если intel нет: бот попросит сначала `/analyze_card`.

---

## `/adjust` (кратко)

Surgical cuts/adds; кнопки Применить / Собрать с нуля / Arena / AI-разбор.  
AI не опирается на память о Standard — только `candidate_whitelist`.

---

## Данные

- Telegram id, последняя колода;
- catalog + card intelligence + meta snapshots.

`/delete_my_data` удаляет профиль и сохранённую колоду (не общий catalog).

---

## FAQ

**AI предложил Shivan Reef**  
После обновления свободный AI после `/analyze` отключён. Используйте `/adjust`.

**`/byd` пишет «нет intelligence»**  
`/analyze_card Name` или админ `/analyze_set SET`.

**Eddymurk Crab как 7-drop**  
После `/analyze_card` в отчёте колоды появится effective MV из БД.
