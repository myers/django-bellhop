"""Management command to run a PostgreSQL NOTIFY-based task worker."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import socket
import traceback
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import quote_plus

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone
from django.utils.module_loading import import_string

from django_bellhop.claiming import TaskClaimer
from django_bellhop.listener import NotifyListener
from django_bellhop.models import Task, TaskStatus

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    """Run a PostgreSQL NOTIFY-based task worker."""

    help = "Run a PostgreSQL NOTIFY-based task worker"

    def add_arguments(self, parser):
        parser.add_argument(
            "--queues",
            "-q",
            nargs="+",
            default=["default"],
            help="Queue names to process (default: 'default')",
        )
        parser.add_argument(
            "--concurrency",
            "-c",
            type=int,
            default=4,
            help="Number of concurrent task executors (default: 4)",
        )
        parser.add_argument(
            "--poll-interval",
            type=float,
            default=60.0,
            help="Fallback polling interval in seconds (default: 60)",
        )
        parser.add_argument(
            "--batch-size",
            type=int,
            default=10,
            help="Max tasks to claim per poll cycle (default: 10)",
        )

    def handle(self, *args, **options):
        queues = options["queues"]
        concurrency = options["concurrency"]
        poll_interval = options["poll_interval"]
        batch_size = options["batch_size"]

        worker_id = f"{socket.gethostname()}-{os.getpid()}"
        self.stdout.write(f"Starting worker {worker_id}")
        self.stdout.write(f"Queues: {', '.join(queues)}")
        self.stdout.write(f"Concurrency: {concurrency}")

        # Run async event loop
        try:
            asyncio.run(
                self.run_worker(
                    worker_id=worker_id,
                    queues=queues,
                    concurrency=concurrency,
                    poll_interval=poll_interval,
                    batch_size=batch_size,
                )
            )
        except KeyboardInterrupt:
            self.stdout.write("Worker shutdown by keyboard interrupt")

    async def run_worker(
        self,
        worker_id: str,
        queues: list[str],
        concurrency: int,
        poll_interval: float,
        batch_size: int,
    ):
        """Main async worker loop."""
        # Build PostgreSQL DSN from Django settings
        db_settings = settings.DATABASES["default"]
        dsn = self._build_dsn(db_settings)

        # Channels to listen on
        channels = [f"django_bellhop_{q}" for q in queues]

        # Semaphore to limit concurrent task execution
        semaphore = asyncio.Semaphore(concurrency)

        # Thread pool for sync task execution
        executor = ThreadPoolExecutor(max_workers=concurrency)

        # Task claimer
        claimer = TaskClaimer(worker_id)

        # Notification handler
        async def on_notify(payload: dict):
            task_id = payload.get("task_id")
            if task_id:
                async with semaphore:
                    await self.process_task_by_id(task_id, claimer, executor)

        # Create listener
        listener = NotifyListener(
            dsn=dsn,
            channels=channels,
            on_notify=on_notify,
        )

        # Shutdown handling
        shutdown_event = asyncio.Event()

        def signal_handler():
            logger.info("Shutdown signal received")
            shutdown_event.set()

        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, signal_handler)

        # Start listener task
        listener_task = asyncio.create_task(listener.start())

        # Fallback polling task (catches tasks missed during restarts)
        async def poll_loop():
            while not shutdown_event.is_set():
                try:
                    await asyncio.sleep(poll_interval)
                    if shutdown_event.is_set():
                        break
                    tasks = claimer.claim_next(queues, batch_size)
                    for task in tasks:
                        async with semaphore:
                            await self.execute_task(task, executor)
                except asyncio.CancelledError:
                    break
                except Exception as e:
                    logger.exception(f"Error in poll loop: {e}")

        poll_task = asyncio.create_task(poll_loop())

        self.stdout.write(self.style.SUCCESS("Worker started, listening for tasks..."))

        # Wait for shutdown
        await shutdown_event.wait()

        # Cleanup
        await listener.stop()
        listener_task.cancel()
        poll_task.cancel()

        try:
            await listener_task
        except asyncio.CancelledError:
            pass

        try:
            await poll_task
        except asyncio.CancelledError:
            pass

        executor.shutdown(wait=True)

        self.stdout.write("Worker shutdown complete")

    async def process_task_by_id(
        self,
        task_id: str,
        claimer: TaskClaimer,
        executor: ThreadPoolExecutor,
    ):
        """Attempt to claim and process a specific task."""
        task = claimer.claim_specific(task_id)
        if task:
            await self.execute_task(task, executor)

    async def execute_task(
        self,
        task: Task,
        executor: ThreadPoolExecutor,
    ):
        """Execute a claimed task in thread pool."""
        loop = asyncio.get_running_loop()

        # Mark as running
        task.status = TaskStatus.RUNNING
        task.started_at = timezone.now()
        task.save(update_fields=["status", "started_at"])

        logger.info(f"Executing task {task.id}: {task.task_path}")

        try:
            # Run sync function in thread pool
            result = await loop.run_in_executor(
                executor,
                self._execute_sync,
                task.task_path,
                task.args_json,
                task.kwargs_json,
            )

            # Mark complete
            task.status = TaskStatus.COMPLETE
            task.result_json = result
            task.completed_at = timezone.now()
            task.save(update_fields=["status", "result_json", "completed_at"])

            logger.info(f"Task {task.id} completed successfully")

        except Exception as e:
            task.status = TaskStatus.FAILED
            task.error_message = str(e)
            task.error_traceback = traceback.format_exc()
            task.completed_at = timezone.now()
            task.save(
                update_fields=[
                    "status",
                    "error_message",
                    "error_traceback",
                    "completed_at",
                ]
            )

            logger.exception(f"Task {task.id} failed: {e}")

            # Check if should retry
            if task.attempt_count < task.max_attempts:
                task.status = TaskStatus.PENDING
                task.save(update_fields=["status"])
                logger.info(
                    f"Task {task.id} scheduled for retry "
                    f"({task.attempt_count}/{task.max_attempts})"
                )

    def _execute_sync(self, task_path: str, args: list, kwargs: dict) -> Any:
        """Execute task function synchronously (runs in thread pool)."""
        close_old_connections()  # Ensure fresh DB connection
        try:
            task_func = import_string(task_path)
            return task_func(*args, **kwargs)
        finally:
            close_old_connections()

    def _build_dsn(self, db_settings: dict) -> str:
        """Build PostgreSQL DSN from Django database settings."""
        user = db_settings.get("USER", "")
        password = db_settings.get("PASSWORD", "")
        host = db_settings.get("HOST", "localhost")
        port = db_settings.get("PORT", "5432")
        name = db_settings.get("NAME", "")

        # URL-encode password to handle special characters
        if password:
            password = quote_plus(password)

        if user and password:
            auth = f"{user}:{password}@"
        elif user:
            auth = f"{user}@"
        else:
            auth = ""

        return f"postgresql://{auth}{host}:{port}/{name}"
