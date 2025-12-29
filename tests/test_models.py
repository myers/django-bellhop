"""Tests for Task model."""

import pytest
from django.db import IntegrityError
from django.utils import timezone

from django_bellhop.models import Task, TaskStatus


@pytest.mark.django_db
class TestTaskModel:
    """Test Task model constraints and behaviors."""

    def test_uuid_auto_generated(self):
        """Task ID is auto-generated UUID."""
        task = Task.objects.create(
            task_path="myapp.tasks.do_thing",
            status=TaskStatus.PENDING,
        )
        assert task.id is not None
        assert len(str(task.id)) == 36  # UUID format

    def test_default_values(self):
        """Default values are set correctly."""
        task = Task.objects.create(task_path="myapp.tasks.test")

        assert task.status == TaskStatus.PENDING
        assert task.queue_name == "default"
        assert task.priority == 0
        assert task.args_json == []
        assert task.kwargs_json == {}
        assert task.attempt_count == 0
        assert task.max_attempts == 3

    def test_priority_constraint_upper_bound(self):
        """Priority must not exceed 100."""
        with pytest.raises(IntegrityError):
            Task.objects.create(
                task_path="myapp.tasks.test",
                priority=101,
            )

    def test_priority_constraint_lower_bound(self):
        """Priority must not be below -100."""
        with pytest.raises(IntegrityError):
            Task.objects.create(
                task_path="myapp.tasks.test",
                priority=-101,
            )

    def test_priority_at_bounds(self):
        """Priority at boundary values is allowed."""
        task_high = Task.objects.create(
            task_path="myapp.tasks.high",
            priority=100,
        )
        task_low = Task.objects.create(
            task_path="myapp.tasks.low",
            priority=-100,
        )

        assert task_high.priority == 100
        assert task_low.priority == -100

    def test_json_fields_accept_complex_data(self):
        """JSON fields handle nested structures."""
        task = Task.objects.create(
            task_path="myapp.tasks.test",
            args_json=[1, "string", {"nested": True}],
            kwargs_json={"config": {"key": "value"}, "items": [1, 2, 3]},
        )

        task.refresh_from_db()
        assert task.args_json[2]["nested"] is True
        assert task.kwargs_json["config"]["key"] == "value"

    def test_str_representation(self):
        """Test string representation."""
        task = Task.objects.create(
            task_path="myapp.tasks.send_email",
            status=TaskStatus.PENDING,
        )
        assert str(task) == "myapp.tasks.send_email (pending)"

    def test_repr_representation(self):
        """Test repr representation."""
        task = Task.objects.create(
            task_path="myapp.tasks.send_email",
            status=TaskStatus.RUNNING,
        )
        assert "Task" in repr(task)
        assert "send_email" in repr(task)
        assert "running" in repr(task)

    def test_all_status_choices(self):
        """All status choices are valid."""
        for status in TaskStatus.values:
            task = Task.objects.create(
                task_path=f"myapp.tasks.test_{status}",
                status=status,
            )
            assert task.status == status

    def test_timestamps_auto_set(self):
        """created_at and scheduled_for are auto-set."""
        before = timezone.now()
        task = Task.objects.create(task_path="myapp.tasks.test")
        after = timezone.now()

        assert before <= task.created_at <= after
        assert before <= task.scheduled_for <= after

    def test_nullable_timestamp_fields(self):
        """Nullable timestamp fields default to None."""
        task = Task.objects.create(task_path="myapp.tasks.test")

        assert task.claimed_at is None
        assert task.started_at is None
        assert task.completed_at is None

    def test_error_fields_default_empty(self):
        """Error fields default to empty strings."""
        task = Task.objects.create(task_path="myapp.tasks.test")

        assert task.error_message == ""
        assert task.error_traceback == ""

    def test_result_json_nullable(self):
        """result_json is nullable."""
        task = Task.objects.create(task_path="myapp.tasks.test")
        assert task.result_json is None

        task.result_json = {"key": "value"}
        task.save()
        task.refresh_from_db()
        assert task.result_json == {"key": "value"}
