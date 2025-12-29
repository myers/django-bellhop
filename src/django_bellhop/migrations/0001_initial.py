"""Initial migration for django_bellhop Task model."""

import uuid

import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):
    """Create the Task model."""

    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="Task",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                (
                    "task_path",
                    models.CharField(
                        db_index=True,
                        help_text="Dotted path to task function: 'myapp.tasks.send_email'",
                        max_length=512,
                    ),
                ),
                (
                    "queue_name",
                    models.CharField(db_index=True, default="default", max_length=128),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("pending", "Pending"),
                            ("claimed", "Claimed"),
                            ("running", "Running"),
                            ("complete", "Complete"),
                            ("failed", "Failed"),
                            ("cancelled", "Cancelled"),
                        ],
                        db_index=True,
                        default="pending",
                        max_length=16,
                    ),
                ),
                ("priority", models.IntegerField(db_index=True, default=0)),
                ("args_json", models.JSONField(default=list)),
                ("kwargs_json", models.JSONField(default=dict)),
                ("result_json", models.JSONField(blank=True, null=True)),
                ("error_message", models.TextField(blank=True)),
                ("error_traceback", models.TextField(blank=True)),
                (
                    "created_at",
                    models.DateTimeField(db_index=True, default=django.utils.timezone.now),
                ),
                (
                    "scheduled_for",
                    models.DateTimeField(db_index=True, default=django.utils.timezone.now),
                ),
                ("claimed_at", models.DateTimeField(blank=True, null=True)),
                ("started_at", models.DateTimeField(blank=True, null=True)),
                ("completed_at", models.DateTimeField(blank=True, null=True)),
                ("claimed_by", models.CharField(blank=True, max_length=256)),
                ("attempt_count", models.PositiveIntegerField(default=0)),
                ("max_attempts", models.PositiveIntegerField(default=3)),
                ("backend_name", models.CharField(default="default", max_length=64)),
            ],
            options={
                "db_table": "django_bellhop_task",
            },
        ),
        migrations.AddIndex(
            model_name="task",
            index=models.Index(
                fields=["status", "queue_name", "scheduled_for", "-priority", "created_at"],
                name="idx_task_claim_query",
            ),
        ),
        migrations.AddIndex(
            model_name="task",
            index=models.Index(
                fields=["status", "completed_at"],
                name="idx_task_cleanup",
            ),
        ),
        migrations.AddConstraint(
            model_name="task",
            constraint=models.CheckConstraint(
                check=models.Q(("priority__gte", -100), ("priority__lte", 100)),
                name="priority_range_check",
            ),
        ),
    ]
