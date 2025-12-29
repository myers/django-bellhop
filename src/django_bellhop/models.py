"""Task model for durable task storage."""

import uuid

from django.db import models
from django.utils import timezone


class TaskStatus(models.TextChoices):
    """Task execution status."""

    PENDING = "pending", "Pending"
    CLAIMED = "claimed", "Claimed"
    RUNNING = "running", "Running"
    COMPLETE = "complete", "Complete"
    FAILED = "failed", "Failed"
    CANCELLED = "cancelled", "Cancelled"


class Task(models.Model):
    """Durable task storage with PostgreSQL-optimized indexing."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Task identification
    task_path = models.CharField(
        max_length=512,
        db_index=True,
        help_text="Dotted path to task function: 'myapp.tasks.send_email'",
    )
    queue_name = models.CharField(max_length=128, default="default", db_index=True)

    # Execution state
    status = models.CharField(
        max_length=16,
        choices=TaskStatus.choices,
        default=TaskStatus.PENDING,
        db_index=True,
    )
    priority = models.IntegerField(default=0, db_index=True)

    # Arguments (JSON-serializable)
    args_json = models.JSONField(default=list)
    kwargs_json = models.JSONField(default=dict)

    # Results
    result_json = models.JSONField(null=True, blank=True)
    error_message = models.TextField(blank=True)
    error_traceback = models.TextField(blank=True)

    # Timing
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    scheduled_for = models.DateTimeField(default=timezone.now, db_index=True)
    claimed_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    # Worker tracking
    claimed_by = models.CharField(max_length=256, blank=True)
    attempt_count = models.PositiveIntegerField(default=0)
    max_attempts = models.PositiveIntegerField(default=3)

    # Backend metadata
    backend_name = models.CharField(max_length=64, default="default")

    class Meta:
        db_table = "django_bellhop_task"
        indexes = [
            # Primary claim query: pending tasks by priority
            models.Index(
                fields=["status", "queue_name", "scheduled_for", "-priority", "created_at"],
                name="idx_task_claim_query",
            ),
            # Cleanup queries
            models.Index(
                fields=["status", "completed_at"],
                name="idx_task_cleanup",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                check=models.Q(priority__gte=-100) & models.Q(priority__lte=100),
                name="priority_range_check",
            ),
        ]

    def __str__(self):
        return f"{self.task_path} ({self.status})"

    def __repr__(self):
        return f"<Task {self.id}: {self.task_path} [{self.status}]>"
