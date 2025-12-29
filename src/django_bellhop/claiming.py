"""Atomic task claiming using SELECT FOR UPDATE SKIP LOCKED."""

from __future__ import annotations

import os
import socket
from typing import Optional

from django.db import connection, transaction
from django.utils import timezone

from .models import Task, TaskStatus


class TaskClaimer:
    """Atomic task claiming using SELECT FOR UPDATE SKIP LOCKED.

    This prevents thundering herd when multiple workers receive
    the same NOTIFY and race to claim the task.
    """

    def __init__(self, worker_id: str | None = None):
        """Initialize the claimer with a worker ID.

        Args:
            worker_id: Unique identifier for this worker.
                       Defaults to hostname-pid.
        """
        self.worker_id = worker_id or f"{socket.gethostname()}-{os.getpid()}"

    def claim_next(
        self,
        queue_names: list[str],
        batch_size: int = 1,
    ) -> list[Task]:
        """Atomically claim up to batch_size tasks from specified queues.

        Uses SKIP LOCKED to avoid blocking on tasks being claimed
        by other workers.

        Args:
            queue_names: List of queue names to claim from.
            batch_size: Maximum number of tasks to claim.

        Returns:
            List of claimed Task objects.
        """
        if not queue_names:
            return []

        now = timezone.now()

        with transaction.atomic():
            # Raw SQL for optimal performance with SKIP LOCKED
            # Django ORM doesn't fully support SKIP LOCKED in all versions
            with connection.cursor() as cursor:
                queue_placeholders = ",".join(["%s"] * len(queue_names))

                cursor.execute(
                    f"""
                    UPDATE django_bellhop_task
                    SET
                        status = %s,
                        claimed_at = %s,
                        claimed_by = %s,
                        attempt_count = attempt_count + 1
                    WHERE id IN (
                        SELECT id FROM django_bellhop_task
                        WHERE status = %s
                          AND queue_name IN ({queue_placeholders})
                          AND scheduled_for <= %s
                          AND attempt_count < max_attempts
                        ORDER BY priority DESC, created_at ASC
                        FOR UPDATE SKIP LOCKED
                        LIMIT %s
                    )
                    RETURNING id
                    """,
                    [
                        TaskStatus.CLAIMED,
                        now,
                        self.worker_id,
                        TaskStatus.PENDING,
                        *queue_names,
                        now,
                        batch_size,
                    ],
                )

                claimed_ids = [row[0] for row in cursor.fetchall()]

        if not claimed_ids:
            return []

        return list(Task.objects.filter(id__in=claimed_ids))

    def claim_specific(self, task_id: str) -> Optional[Task]:
        """Attempt to claim a specific task by ID.

        Used when NOTIFY contains task_id and worker wants
        to claim that specific task.

        Args:
            task_id: The UUID of the task to claim.

        Returns:
            The claimed Task, or None if already claimed.
        """
        now = timezone.now()

        with transaction.atomic():
            try:
                task = Task.objects.select_for_update(skip_locked=True).get(
                    id=task_id,
                    status=TaskStatus.PENDING,
                    scheduled_for__lte=now,
                )
                task.status = TaskStatus.CLAIMED
                task.claimed_at = now
                task.claimed_by = self.worker_id
                task.attempt_count += 1
                task.save(
                    update_fields=[
                        "status",
                        "claimed_at",
                        "claimed_by",
                        "attempt_count",
                    ]
                )
                return task
            except Task.DoesNotExist:
                # Already claimed by another worker or doesn't exist
                return None

    def release(self, task: Task) -> None:
        """Release a claimed task back to pending status.

        Used when a worker fails to process a task and wants to
        allow another worker to pick it up.

        Args:
            task: The task to release.
        """
        with transaction.atomic():
            Task.objects.filter(id=task.id, status=TaskStatus.CLAIMED).update(
                status=TaskStatus.PENDING,
                claimed_at=None,
                claimed_by="",
            )
