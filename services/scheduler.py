from apscheduler.schedulers.asyncio import AsyncIOScheduler


def schedule_daily(job_fn, hour: int = 4, minute: int = 0) -> AsyncIOScheduler:
    s = AsyncIOScheduler()
    s.add_job(job_fn, "cron", hour=hour, minute=minute)
    s.start()
    return s
