"""Async PostgreSQL NOTIFY listener using psycopg3."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Awaitable, Callable

import psycopg
from psycopg import sql

logger = logging.getLogger(__name__)


class NotifyListener:
    """Async PostgreSQL NOTIFY listener using psycopg3.

    Handles connection management, automatic reconnection,
    and message dispatching to worker callbacks.
    """

    def __init__(
        self,
        dsn: str,
        channels: list[str],
        on_notify: Callable[[dict], Awaitable[None]],
        reconnect_delay: float = 1.0,
        max_reconnect_delay: float = 30.0,
    ):
        """Initialize the listener.

        Args:
            dsn: PostgreSQL connection string.
            channels: List of channel names to listen on.
            on_notify: Async callback for notifications.
            reconnect_delay: Initial delay between reconnection attempts.
            max_reconnect_delay: Maximum delay between reconnection attempts.
        """
        self.dsn = dsn
        self.channels = channels
        self.on_notify = on_notify
        self.reconnect_delay = reconnect_delay
        self.max_reconnect_delay = max_reconnect_delay
        self._running = False
        self._connection: psycopg.AsyncConnection | None = None

    async def start(self) -> None:
        """Start listening for notifications.

        This method runs until stop() is called, automatically
        reconnecting on connection failures.
        """
        self._running = True
        delay = self.reconnect_delay

        while self._running:
            try:
                async with await psycopg.AsyncConnection.connect(
                    self.dsn,
                    autocommit=True,
                ) as conn:
                    self._connection = conn
                    delay = self.reconnect_delay  # Reset delay on success

                    # Subscribe to channels
                    for channel in self.channels:
                        await conn.execute(
                            sql.SQL("LISTEN {}").format(sql.Identifier(channel))
                        )
                        logger.info(f"Listening on channel: {channel}")

                    # Process notifications
                    async for notify in conn.notifies():
                        if not self._running:
                            break

                        try:
                            payload = json.loads(notify.payload) if notify.payload else {}
                            payload["_channel"] = notify.channel
                            await self.on_notify(payload)
                        except json.JSONDecodeError:
                            logger.warning(f"Invalid JSON in notification: {notify.payload}")
                        except Exception as e:
                            logger.exception(f"Error handling notification: {e}")

            except psycopg.OperationalError as e:
                if not self._running:
                    break
                logger.warning(f"Database connection lost: {e}, reconnecting in {delay}s")
                await asyncio.sleep(delay)
                delay = min(delay * 2, self.max_reconnect_delay)
            except Exception as e:
                if not self._running:
                    break
                logger.exception(f"Unexpected error in listener: {e}")
                await asyncio.sleep(delay)
                delay = min(delay * 2, self.max_reconnect_delay)

    async def stop(self) -> None:
        """Stop listening and close connection."""
        self._running = False
        if self._connection:
            try:
                await self._connection.close()
            except Exception:
                pass
            self._connection = None

    @property
    def is_running(self) -> bool:
        """Check if the listener is running."""
        return self._running
