import asyncio
import logging

from fastapi import FastAPI, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.db import engine
from app.routes.webhooks import router as webhook_router

app = FastAPI(title="Hookwell")
app.include_router(webhook_router)

logger = logging.getLogger(__name__)
health_lock = asyncio.Lock()


def check_database():
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))


def on_health_check_done(task: asyncio.Task):
    health_lock.release()

    if not task.cancelled():
        error = task.exception()

        if error is not None:
            logger.warning("Database health check failed: %s", error)


@app.get("/health")
async def health():
    if health_lock.locked():
        raise HTTPException(
            status_code=503,
            detail="Database check already in progress",
        )

    await health_lock.acquire()

    task = asyncio.create_task(asyncio.to_thread(check_database))

    task.add_done_callback(on_health_check_done)

    try:
        await asyncio.wait_for(
            asyncio.shield(task),
            timeout=3,
        )

        return {
            "status": "healthy",
            "database": "connected",
        }

    except (TimeoutError, SQLAlchemyError):
        raise HTTPException(
            status_code=503,
            detail="Database unavailable",
        ) from None
