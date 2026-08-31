# ManaCalc

Telegram bot for Magic: The Gathering mana **simulation** and AI analysis of results (Standard).

## Features

- Decklist ingest (text, Arena/MTGO, qty-optional lists, txt/docx/pdf/rtf)
- Card resolution via Scryfall (fuzzy)
- Mana curve, pips, Karsten land-count diagnostic
- Monte Carlo goldfish OTP/OTD (5k/10k): 1 land = 1 mana; curve / color / tapped misses
- Special-land plugins (Starting Town, Multiversal Passage, Verge, shocks, fast/check)
- Optional RouterAI narration of **simulation stats** (no land swaps)
- MTG Arena export (`/export`)
- Optional manabase builder (`ENABLE_MANABASE_BUILDER=true`: `/adjust`, `/lands`, `/byd`)

## Quick start

```bash
cp .env.example .env
# Set BOT_TOKEN from @BotFather

python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

mkdir -p data
python -m app.main
```

Or with Docker:

```bash
cp .env.example .env
# edit BOT_TOKEN
docker compose up --build
```

## Commands

Пользовательская инструкция (RU): [`docs/USER_GUIDE.ru.md`](docs/USER_GUIDE.ru.md)

| Command | Description |
|---------|-------------|
| `/start` | Welcome & help |
| `/analyze` | Upload or paste a decklist |
| `/simulate` | OTP/OTD · 5k/10k · curve/color/tapped |
| `/export` | Export MTG Arena decklist |
| `/advice` | Local tips only (no free-form AI) |
| `/analyze_card` | High-reasoning single-card analysis → DB |
| `/privacy` | Privacy & Fan Content Policy |
| `/delete_my_data` | Delete stored user data |
| `/help` | Help |

## Environment

See [`.env.example`](.env.example). Never commit `.env`.

### Telegram egress (this VPS)

`api.telegram.org` is often unreachable from the host. Set one of:

- `TELEGRAM_API_BASE_URL` — Cloudflare Worker that forwards to Bot API  
  (see [`scripts/cloudflare-telegram-proxy/README.md`](scripts/cloudflare-telegram-proxy/README.md))
- `TELEGRAM_BOT_PROXY` — `socks5://…` or `http://…`

Do not set both; base URL wins.

## License / compliance

Card data via [Scryfall](https://scryfall.com). Metagame land rates via [magic.gg](https://magic.gg/decklists) Standard decklists (Spicerack shut down May 2026). Subject to Wizards of the Coast Fan Content Policy and Scryfall API terms. Not affiliated with Wizards or Scryfall.
