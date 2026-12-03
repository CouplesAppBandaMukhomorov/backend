import asyncio
import logging

from app.core.config import get_settings
from app.db.session import session_factory
from app.services import delivery_service, reminder_service

logger = logging.getLogger(__name__)


async def run() -> None:
    while True:
        try:
            async with session_factory() as db:
                await reminder_service.scan_due(db)
        except Exception:
            logger.exception("Could not scan calendar reminders")
        try:
            async with session_factory() as db:
                await delivery_service.deliver_batch(db)
        except Exception:
            logger.exception("Could not process delivery jobs")
        await asyncio.sleep(get_settings().delivery_poll_seconds)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run())
