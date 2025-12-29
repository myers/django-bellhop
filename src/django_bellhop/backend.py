"""PostgreSQL NOTIFY/LISTEN backend for Django Tasks."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils import timezone
from django.utils.module_loading import import_string

from .models import Task, TaskStatus

if TYPE_CHECKING:
    from django.tasks.task import Task as DjangoTask


class ResultStatus:
    """Task result status constants.

    These mirror the statuses from django.tasks.task.ResultStatus
    for compatibility.
    """

    NEW = "NEW"
    RUNNING = "RUNNING"
    COMPLETE = "COMPLETE"
    FAILED = "FAILED"


class TaskResult:
    """Result of an enqueued task.

    This class mirrors django.tasks.task.TaskResult for compatibility.
    """

    def __init__(
        self,
        task: Any,
        id: str,
        status: str,
        args: tuple,
        kwargs: dict,
        backend: str,
    ):
        self.task = task
        self.id = id
        self.status = status
        self.args = args
        self.kwargs = kwargs
        self.backend = backend
        self._result: Any = None
        self._exception: Exception | None = None

    @property
    def result(self) -> Any:
        """Get the task result value."""
        if self.status != ResultStatus.COMPLETE:
            raise ValueError("Task has not completed successfully")
        return self._result

    @property
    def exception(self) -> Exception | None:
        """Get the exception if task failed."""
        return self._exception


class PGNotifyBackend:
    """PostgreSQL NOTIFY/LISTEN backend for django.tasks.

    This backend stores tasks in a PostgreSQL table and uses NOTIFY/LISTEN
    for instant worker notification when tasks are enqueued.

    Settings example::

        TASKS = {
            "default": {
                "BACKEND": "django_bellhop.backend.PGNotifyBackend",
                "OPTIONS": {
                    "queue_name": "default",
                    "max_attempts": 3,
                    "result_ttl": 86400,  # seconds
                }
            }
        }
    """

    def __init__(self, options: dict | None = None):
        """Initialize the backend with options.

        Args:
            options: Backend configuration options.
        """
        options = options or {}
        self.queue_name = options.get("queue_name", "default")
        self.max_attempts = options.get("max_attempts", 3)
        self.result_ttl = options.get("result_ttl", 86400)
        self.alias = "default"

    @classmethod
    def validate_task(cls, task: DjangoTask) -> None:
        """Validate that a task can be enqueued with this backend.

        Args:
            task: The task to validate.

        Raises:
            ValueError: If task arguments are not JSON-serializable.
        """
        # Check that task has required attributes
        if not hasattr(task, "func"):
            raise ValueError("Task must have a 'func' attribute")

    def _validate_json_serializable(self, args: tuple, kwargs: dict) -> None:
        """Validate that arguments are JSON-serializable.

        Args:
            args: Positional arguments.
            kwargs: Keyword arguments.

        Raises:
            ValueError: If arguments are not JSON-serializable.
        """
        try:
            json.dumps(list(args))
            json.dumps(kwargs)
        except (TypeError, ValueError) as e:
            raise ValueError(f"Task arguments must be JSON-serializable: {e}")

    def enqueue(
        self,
        task: Any,
        args: tuple | None = None,
        kwargs: dict | None = None,
        *,
        priority: int | None = None,
        queue_name: str | None = None,
        run_after: datetime | None = None,
    ) -> TaskResult:
        """Enqueue a task for background execution.

        The PostgreSQL trigger automatically sends NOTIFY on insert.

        Args:
            task: The task function or task object to enqueue.
            args: Positional arguments for the task.
            kwargs: Keyword arguments for the task.
            priority: Task priority (-100 to 100, higher runs first).
            queue_name: Override the default queue name.
            run_after: Schedule task for future execution.

        Returns:
            TaskResult with the task ID and initial status.
        """
        args = args or ()
        kwargs = kwargs or {}

        self._validate_json_serializable(args, kwargs)

        task_id = uuid.uuid4()
        effective_queue = queue_name or self.queue_name
        effective_priority = priority if priority is not None else getattr(task, "priority", 0)
        scheduled_for = run_after or timezone.now()

        # Get task path from function or task object
        if hasattr(task, "func"):
            task_func = task.func
        else:
            task_func = task

        task_path = f"{task_func.__module__}.{task_func.__qualname__}"

        with transaction.atomic():
            Task.objects.create(
                id=task_id,
                task_path=task_path,
                queue_name=effective_queue,
                status=TaskStatus.PENDING,
                priority=effective_priority,
                args_json=list(args),
                kwargs_json=kwargs,
                scheduled_for=scheduled_for,
                max_attempts=self.max_attempts,
                backend_name=self.alias,
            )

        return TaskResult(
            task=task,
            id=str(task_id),
            status=ResultStatus.NEW,
            args=args,
            kwargs=kwargs,
            backend=self.alias,
        )

    def get_result(self, result_id: str) -> TaskResult:
        """Retrieve current status and result of a task.

        Args:
            result_id: The task ID.

        Returns:
            TaskResult with current status and result.

        Raises:
            KeyError: If task not found.
        """
        try:
            db_task = Task.objects.get(id=result_id)
        except Task.DoesNotExist:
            raise KeyError(f"Task {result_id} not found")

        # Map internal status to ResultStatus
        status_map = {
            TaskStatus.PENDING: ResultStatus.NEW,
            TaskStatus.CLAIMED: ResultStatus.NEW,
            TaskStatus.RUNNING: ResultStatus.RUNNING,
            TaskStatus.COMPLETE: ResultStatus.COMPLETE,
            TaskStatus.FAILED: ResultStatus.FAILED,
            TaskStatus.CANCELLED: ResultStatus.FAILED,
        }

        # Reconstruct the task function
        task_func = import_string(db_task.task_path)

        result = TaskResult(
            task=task_func,
            id=str(db_task.id),
            status=status_map.get(db_task.status, ResultStatus.NEW),
            args=tuple(db_task.args_json),
            kwargs=db_task.kwargs_json,
            backend=self.alias,
        )

        if db_task.status == TaskStatus.COMPLETE:
            result._result = db_task.result_json
        elif db_task.status == TaskStatus.FAILED:
            result._exception = Exception(db_task.error_message)

        return result

    def close(self) -> None:
        """Cleanup any backend resources.

        Database connections are managed by Django, so nothing to do here.
        """
        pass
