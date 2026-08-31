# ManaCalc — инструкция по использованию

Telegram-бот: [**@Mtg_manacalc_bot**](https://t.me/Mtg_manacalc_bot)

Основная функция — **симуляция маны** (OTP/OTD, 5k/10k) и **ИИ-разбор результатов**. Бот не подбирает манабазу и не собирает колоду (команды `/adjust`, `/lands`, `/byd` скрыты, пока `ENABLE_MANABASE_BUILDER=false`).

- загрузка списка карт (Arena/MTGO, `4 Name`, `Name x4`, имена по строкам);
- распознавание карт через Scryfall (fuzzy), кривая, pips, формула Карстена по числу земель;
- симуляция goldfish: 1 земля = 1 мана выбранного цвета; utility-земли (Starting Town, Multiversal Passage, Verge, шоки, fast/check) с отдельными правилами;
- статистика промахов **curve / color / tapped**;
- ИИ интерпретирует симуляцию, **не предлагает замены земель**.

---

## Быстрый старт

1. `/analyze` — деклист текстом или файлом (можно без количеств, по одному имени на строку).
2. `/simulate` — OTP или OTD, 5000 или 10000 игр.
3. Кнопка **ИИ-разбор симуляции** (если включён `ENABLE_AI_ADVICE`).
4. `/export` — Arena.

---

## Команды

| Команда | Что делает |
|---------|------------|
| `/analyze` | Загрузить деклист |
| `/simulate` | Симуляция OTP/OTD · 5k/10k · curve/color/tapped |
| `/export` | Arena |
| `/advice` | **Только локальные** tips |
| `/analyze_card Name` | High-reasoning разбор одной карты → БД |
| `/help` / `/privacy` / `/delete_my_data` | Справка / данные |

Если `ENABLE_MANABASE_BUILDER=true` (не по умолчанию): `/adjust`, `/lands`, `/byd`.

**Админ** (`ADMIN_IDS`):

| Команда | Что делает |
|---------|------------|
| `/sync_lands` | Каталог земель Standard (Scryfall) → `/adjust` |
| `/sync_cards` | Каталог всех `legal:standard` карт → `/analyze_set`, `/byd` |
| `/sync_meta` | Meta-ставки земель (magic.gg Standard ranked + paper tops) |
| `/analyze_set` | High-reasoning анализ карт **по сету** (бюджет) |
| `/cancel_analyze_set [SET\|#id]` | Остановить pending/running job (после текущей карты) |
| `/export_intel_md [SET]` | Выгрузить уже готовый card intel из БД в `docs/card_intelligence/` (без AI) |

### Порядок sync (свежая БД / после ротации)

1. `/sync_lands` — земли для whitelist `/adjust` (десятки секунд → `Done. N lands…`).
2. `/sync_cards` — полный каталог (1–3+ мин → `Standard catalog: N cards…`). **Обязателен** перед `/analyze_set` / `/analyze_card` / `/byd`.
3. `/sync_meta` — meta с **magic.gg** (Traditional Standard Ranked + недавние Standard Top-листы). Spicerack выключен (май 2026). С VPS нужен CF Worker: `MAGICGG_BASE_URL` (см. `scripts/cloudflare-magicgg-proxy/`). Проверка: `./scripts/cloudflare-magicgg-proxy/status-check.sh`. `/adjust` без meta опирается на staple priors.

Затем: `/analyze_set` → кнопки set codes → reasoning-модель → job в БД.

Пикер сетов показывает только premiere-продукты (`expansion` / `core`) с достаточным числом карт в каталоге (без EDH/masters/дуэлей и единичных репринтов). Сортировка — по дате выхода (новые сверху).

### Reasoning-модели (`/analyze_set`, `/analyze_card`)

В `.env` (через запятую — несколько кнопок в пикере):

```env
ROUTERAI_REASONING_MODEL=openai/o3
ROUTERAI_REASONING_MODELS=openai/o3,openai/gpt-4o,deepseek/deepseek-r1
```

После правки — перезапуск бота. Slug’и должны быть доступны на RouterAI.

| Симптом | Команда |
|---------|---------|
| `/analyze_set` без сетов / «Каталог пуст» | `/sync_cards` |
| `/byd` / `/analyze_card` — нет карты в catalog | `/sync_cards` |
| `/adjust` — мало легальных земель | `/sync_lands` |
| Meta / land rates устарели | `/sync_meta` |
| `/sync_meta` → ConnectTimeout / пустой magic.gg | `MAGICGG_BASE_URL` = CF Worker (`scripts/cloudflare-magicgg-proxy`) |
| Spicerack 502 / upstream-timeout | Ожидаемо: Spicerack shut down — используйте magic.gg |
| `Admin only.` | id в `ADMIN_IDS`, перезапуск бота |
| В пикере одна модель / не та модель | `ROUTERAI_REASONING_MODELS` в `.env` + рестарт |

---

## Почему нет AI сразу после `/analyze`

Модели «запоминают» старый Standard и предлагают rotated карты.  
После загрузки — только детерминированный отчёт. ИИ смотрит на **цифры симуляции** и не предлагает конкретные земли. Разбор карт — `/analyze_card` / `/analyze_set` с записью в БД.

### Промахи on-curve

Попытка = заклинание в руке на ходу своего CMC. Корзины взаимоисключающие:

1. **curve** — на столе меньше земель, чем CMC;
2. **color** — земель ≥ CMC, но даже все развёрнутые не платят цвет;
3. **tapped** — цвет есть, но часть земель вошла повёрнутой.

---

## Card intelligence и `/byd`

1. Админ: `/sync_cards` → полный Standard catalog.
2. Админ: `/analyze_set` → выбрать сет и reasoning-модель → карты пишутся в `card_intelligence` (роли, needs/provides tags, **effective MV**, cost modifiers).
3. Или точечно: `/analyze_card Eddymurk Crab` — в БД попадёт, что карта часто стоит ~2, а не 7.
4. Параллельно с БД анализ сохраняется в Markdown: [`docs/card_intelligence/`](card_intelligence/) (`SET/card-name.md`, индексы `_index.md`). Удобно для ручного ревью в git.
5. Пользователь: `/byd Eddymurk Crab` — детерминированная сборка по синергии + манабаза, только карты из catalog.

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
Свободный AI после `/analyze` отключён. ИИ-разбор симуляции не должен предлагать замены земель.

**`/byd` пишет «нет intelligence»**  
`/analyze_card Name` или админ `/analyze_set SET`.

**Eddymurk Crab как 7-drop**  
После `/analyze_card` в отчёте колоды появится effective MV из БД.
