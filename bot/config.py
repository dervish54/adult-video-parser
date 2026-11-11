import os

from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
REQUEST_TIMEOUT = float(os.environ.get("REQUEST_TIMEOUT", "10"))
PAGE_SIZE = int(os.environ.get("PAGE_SIZE", "5"))
DATA_DIR = os.environ.get("DATA_DIR", "data")
ALLOWED_USER_IDS = [int(p) for p in os.environ.get("ALLOWED_USER_IDS", "").split(",") if p.strip().isdigit()]
VALIDATE_LINKS = os.environ.get("VALIDATE_LINKS", "1") not in ("0", "false", "")
SOURCE_RETRIES = int(os.environ.get("SOURCE_RETRIES", "1"))
CATALOG_REFRESH_HOUR = int(os.environ.get("CATALOG_REFRESH_HOUR", "4"))
