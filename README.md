# Telegram Video Search Bot

A Python Telegram bot that searches video sources and sends links and previews. It provides source-specific sorting, tag search, category filters, per-user settings, and a history of delivered URLs. Runtime state is stored in local JSON files; no database is required.

## Linux installation

Use Python 3.10 or newer. On Debian or Ubuntu:

```sh
sudo apt-get update
sudo apt-get install python3 python3-venv ffmpeg
cd /path/to/repository
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
chmod 600 .env
mkdir -p data
```

Set `BOT_TOKEN` in `.env` to the token issued by Telegram BotFather. Set `ALLOWED_USER_IDS` to a comma-separated list of Telegram user IDs to restrict access. An empty list permits all users. Set `CIVITAI_API_TOKEN` if you use the Civitai integrations.

Start the bot from the repository root:

```sh
.venv/bin/python -m bot
```

Open the bot in Telegram and send `/start`. Choose a search mode or a source, review the search settings, and confirm. Each source can return up to 10 results per batch. Source support for tags, categories, periods, and sorting differs. Upstream API changes, authentication, and rate limits can affect results.

Only run one polling process per bot token. Stop an existing deployment before starting another one.

## Run as a Linux service

Place the repository at `/opt/video-search-bot` and create the virtual environment there. The service uses that fixed path.

```sh
sudo useradd --system --home-dir /opt/video-search-bot --shell /usr/sbin/nologin video-bot
sudo chown -R video-bot:video-bot /opt/video-search-bot
sudo chmod 600 /opt/video-search-bot/.env
sudo cp deploy/video-search-bot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now video-search-bot
sudo systemctl status video-search-bot
sudo journalctl -u video-search-bot -f
```

The service starts at boot and restarts after the process exits. Back up `data/` to preserve user preferences and delivery history. An in-progress menu or search may need to be started again after a restart.

## Optional integrations

Blurred export previews use ImageKit. Set `IMAGEKIT_PRIVATE_KEY` and your own `IMAGEKIT_URL_ENDPOINT`. FFmpeg provides frame extraction when no poster is available. Google Sheets export needs a service-account credential file at `data/google_service_account.json` and access settings at `data/google_sheets_access.json`; see `services/google_sheets_export.py` for the accepted fields. These files contain private configuration and must not be committed. Local spreadsheet export and normal search do not require Google credentials.

Some sources use cookies stored in `data/`. A fresh installation has no authenticated source sessions. Configure only accounts and sources that you are authorized to access. Playwright is used only for the optional RealFakeGirls login helper; install its browser with `.venv/bin/python -m playwright install chromium` if you use that helper.

Pinned Civitai Red tags are configured in `config/source_menus/civitai_red_pinned_tags.json`. The catalog refreshes at startup when stale and daily at `CATALOG_REFRESH_HOUR`, using the host timezone.

## Development

```sh
.venv/bin/python -m pytest -q
```

Parsers are in `parsers/`, Telegram menus are in `bot/`, shared filtering and export code are in `services/`, and file stores are in `stores/`. Add tests for changed behavior. Keep credentials, cookies, runtime data, and captured private responses out of contributions. Report security issues privately to the repository owner; do not include credentials in public issues.

## License

No license is provided.
