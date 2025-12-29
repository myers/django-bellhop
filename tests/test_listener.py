"""Tests for NotifyListener."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from django_bellhop.listener import NotifyListener


class AsyncIteratorMock:
    """Helper for async iteration in tests."""

    def __init__(self, items):
        self.items = iter(items)
        self._exhausted = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self.items)
        except StopIteration:
            self._exhausted = True
            # Keep waiting to simulate blocking LISTEN
            await asyncio.sleep(10)
            raise StopAsyncIteration


class TestNotifyListener:
    """Test async NOTIFY listener."""

    def test_init(self):
        """Listener initializes with correct attributes."""
        listener = NotifyListener(
            dsn="postgresql://test",
            channels=["channel1", "channel2"],
            on_notify=AsyncMock(),
            reconnect_delay=2.0,
            max_reconnect_delay=60.0,
        )

        assert listener.dsn == "postgresql://test"
        assert listener.channels == ["channel1", "channel2"]
        assert listener.reconnect_delay == 2.0
        assert listener.max_reconnect_delay == 60.0
        assert not listener.is_running

    @pytest.mark.asyncio
    async def test_listener_subscribes_to_channels(self):
        """Listener executes LISTEN for each channel."""
        execute_calls = []

        async def mock_execute(query):
            execute_calls.append(str(query))

        mock_conn = AsyncMock()
        mock_conn.execute = mock_execute
        mock_conn.notifies.return_value = AsyncIteratorMock([])

        # Create async context manager mock
        async def mock_connect(*args, **kwargs):
            return mock_conn

        mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_conn.__aexit__ = AsyncMock(return_value=None)

        with patch("psycopg.AsyncConnection.connect", mock_connect):
            listener = NotifyListener(
                dsn="postgresql://test",
                channels=["django_bellhop_default", "django_bellhop_high"],
                on_notify=AsyncMock(),
            )

            # Start and immediately stop
            task = asyncio.create_task(listener.start())
            await asyncio.sleep(0.1)
            await listener.stop()
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        # Should have executed LISTEN for both channels
        assert len(execute_calls) >= 2

    @pytest.mark.asyncio
    async def test_listener_dispatches_notifications(self):
        """Notifications trigger on_notify callback."""
        callback = AsyncMock()

        # Mock notification
        mock_notify = MagicMock()
        mock_notify.channel = "django_bellhop_default"
        mock_notify.payload = '{"task_id": "123", "queue": "default"}'

        mock_conn = AsyncMock()
        mock_conn.execute = AsyncMock()
        mock_conn.notifies.return_value = AsyncIteratorMock([mock_notify])
        mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_conn.__aexit__ = AsyncMock(return_value=None)

        async def mock_connect(*args, **kwargs):
            return mock_conn

        with patch("psycopg.AsyncConnection.connect", mock_connect):
            listener = NotifyListener(
                dsn="postgresql://test",
                channels=["django_bellhop_default"],
                on_notify=callback,
            )

            task = asyncio.create_task(listener.start())
            await asyncio.sleep(0.1)
            await listener.stop()
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        # Callback should receive parsed payload
        assert callback.called
        call_args = callback.call_args[0][0]
        assert call_args["task_id"] == "123"
        assert call_args["_channel"] == "django_bellhop_default"

    @pytest.mark.asyncio
    async def test_listener_handles_invalid_json(self):
        """Invalid JSON payloads are logged but don't crash."""
        callback = AsyncMock()

        mock_notify = MagicMock()
        mock_notify.channel = "django_bellhop_default"
        mock_notify.payload = "not valid json"

        mock_conn = AsyncMock()
        mock_conn.execute = AsyncMock()
        mock_conn.notifies.return_value = AsyncIteratorMock([mock_notify])
        mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_conn.__aexit__ = AsyncMock(return_value=None)

        async def mock_connect(*args, **kwargs):
            return mock_conn

        with patch("psycopg.AsyncConnection.connect", mock_connect):
            listener = NotifyListener(
                dsn="postgresql://test",
                channels=["django_bellhop_default"],
                on_notify=callback,
            )

            task = asyncio.create_task(listener.start())
            await asyncio.sleep(0.1)
            await listener.stop()
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        # Callback should not be called for invalid JSON
        assert not callback.called

    @pytest.mark.asyncio
    async def test_listener_handles_empty_payload(self):
        """Empty payload is handled gracefully."""
        callback = AsyncMock()

        mock_notify = MagicMock()
        mock_notify.channel = "django_bellhop_default"
        mock_notify.payload = None

        mock_conn = AsyncMock()
        mock_conn.execute = AsyncMock()
        mock_conn.notifies.return_value = AsyncIteratorMock([mock_notify])
        mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_conn.__aexit__ = AsyncMock(return_value=None)

        async def mock_connect(*args, **kwargs):
            return mock_conn

        with patch("psycopg.AsyncConnection.connect", mock_connect):
            listener = NotifyListener(
                dsn="postgresql://test",
                channels=["django_bellhop_default"],
                on_notify=callback,
            )

            task = asyncio.create_task(listener.start())
            await asyncio.sleep(0.1)
            await listener.stop()
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        # Callback should be called with empty dict plus channel
        assert callback.called
        call_args = callback.call_args[0][0]
        assert call_args == {"_channel": "django_bellhop_default"}

    @pytest.mark.asyncio
    async def test_listener_handles_callback_error(self):
        """Callback errors are caught and logged."""
        callback = AsyncMock(side_effect=ValueError("callback error"))

        mock_notify = MagicMock()
        mock_notify.channel = "django_bellhop_default"
        mock_notify.payload = '{"task_id": "123"}'

        mock_conn = AsyncMock()
        mock_conn.execute = AsyncMock()
        mock_conn.notifies.return_value = AsyncIteratorMock([mock_notify])
        mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_conn.__aexit__ = AsyncMock(return_value=None)

        async def mock_connect(*args, **kwargs):
            return mock_conn

        with patch("psycopg.AsyncConnection.connect", mock_connect):
            listener = NotifyListener(
                dsn="postgresql://test",
                channels=["django_bellhop_default"],
                on_notify=callback,
            )

            # Should not raise
            task = asyncio.create_task(listener.start())
            await asyncio.sleep(0.1)
            await listener.stop()
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    @pytest.mark.asyncio
    async def test_stop_sets_running_false(self):
        """stop() sets is_running to False."""
        listener = NotifyListener(
            dsn="postgresql://test",
            channels=["test"],
            on_notify=AsyncMock(),
        )

        listener._running = True
        await listener.stop()

        assert not listener.is_running

    @pytest.mark.asyncio
    async def test_is_running_property(self):
        """is_running reflects internal state."""
        listener = NotifyListener(
            dsn="postgresql://test",
            channels=["test"],
            on_notify=AsyncMock(),
        )

        assert not listener.is_running

        listener._running = True
        assert listener.is_running

        listener._running = False
        assert not listener.is_running
