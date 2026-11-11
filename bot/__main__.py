import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from bot.config import BOT_TOKEN, CATALOG_REFRESH_HOUR
from bot.wizard import router, PARSERS
from bot.export import recover_interrupted_exports, shutdown_exports
from services.catalog_job import refresh_catalog, catalog_stale
from services.scheduler import schedule_daily
from stores.catalog_store import load_catalog

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")


async def main():
    recover_interrupted_exports()
    bot = Bot(BOT_TOKEN)
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)

    async def catalog_job():
        await refresh_catalog({k: p for k, p in PARSERS.items()})

    schedule_daily(catalog_job, hour=CATALOG_REFRESH_HOUR)
    if catalog_stale(load_catalog()):
        asyncio.create_task(catalog_job())

    try:
        await dp.start_polling(bot)
    finally:
        await shutdown_exports()


if __name__ == "__main__":
    asyncio.run(main())
