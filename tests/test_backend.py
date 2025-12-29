"""Tests for PGNotifyBackend."""

import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from django_bellhop.backend import PGNotifyBackend, ResultStatus, TaskResult
from django_bellhop.models import Task, TaskStatus


@pytest.mark.django_db
class TestPGNotifyBackend:
    """Test the backend's API implementation."""

    def test_init_with_defaults(self):
        """Backend initializes with default options."""
        backend = PGNotifyBackend()

        assert backend.queue_name == "default"
        assert backend.max_attempts == 3
        assert backend.result_ttl == 86400

    def test_init_with_custom_options(self):
        """Backend initializes with custom options."""
        backend = PGNotifyBackend(
            options={
                "queue_name": "custom",
                "max_attempts": 5,
                "result_ttl": 3600,
            }
        )

        assert backend.queue_name == "custom"
        assert backend.max_attempts == 5
        assert backend.result_ttl == 3600

    def test_enqueue_creates_task_record(self, backend, sample_task):
        """Enqueueing creates a Task model instance."""
        result = backend.enqueue(
            sample_task,
            args=(1, 2),
            kwargs={},
        )

        assert result.status == ResultStatus.NEW
        assert Task.objects.filter(id=result.id).exists()

        db_task = Task.objects.get(id=result.id)
        assert db_task.status == TaskStatus.PENDING
        assert db_task.args_json == [1, 2]
        assert db_task.queue_name == "test"

    def test_enqueue_with_priority(self, backend, sample_task):
        """Priority is stored correctly."""
        result = backend.enqueue(
            sample_task,
            args=(1, 2),
            kwargs={},
            priority=10,
        )

        db_task = Task.objects.get(id=result.id)
        assert db_task.priority == 10

    def test_enqueue_with_negative_priority(self, backend, sample_task):
        """Negative priority is stored correctly."""
        result = backend.enqueue(
            sample_task,
            args=(1, 2),
            kwargs={},
            priority=-50,
        )

        db_task = Task.objects.get(id=result.id)
        assert db_task.priority == -50

    def test_enqueue_with_custom_queue(self, backend, sample_task):
        """Queue name can be overridden."""
        result = backend.enqueue(
            sample_task,
            args=(1, 2),
            kwargs={},
            queue_name="high_priority",
        )

        db_task = Task.objects.get(id=result.id)
        assert db_task.queue_name == "high_priority"

    def test_enqueue_with_scheduled_time(self, backend, sample_task):
        """Tasks can be scheduled for future execution."""
        future = timezone.now() + timedelta(hours=1)
        result = backend.enqueue(
            sample_task,
            args=(1, 2),
            kwargs={},
            run_after=future,
        )

        db_task = Task.objects.get(id=result.id)
        # Compare timestamps with some tolerance
        assert abs((db_task.scheduled_for - future).total_seconds()) < 1

    def test_enqueue_validates_json_serializable_args(self, backend, sample_task):
        """Non-JSON-serializable args raise ValueError."""
        with pytest.raises(ValueError, match="JSON-serializable"):
            backend.enqueue(
                sample_task,
                args=(object(),),
                kwargs={},
            )

    def test_enqueue_validates_json_serializable_kwargs(self, backend, sample_task):
        """Non-JSON-serializable kwargs raise ValueError."""
        with pytest.raises(ValueError, match="JSON-serializable"):
            backend.enqueue(
                sample_task,
                args=(),
                kwargs={"callback": lambda x: x},
            )

    def test_enqueue_with_empty_args(self, backend, sample_task):
        """Enqueueing with no args/kwargs works."""
        result = backend.enqueue(sample_task)

        db_task = Task.objects.get(id=result.id)
        assert db_task.args_json == []
        assert db_task.kwargs_json == {}

    def test_enqueue_returns_task_result(self, backend, sample_task):
        """Enqueue returns a TaskResult object."""
        result = backend.enqueue(
            sample_task,
            args=(1, 2),
            kwargs={"key": "value"},
        )

        assert isinstance(result, TaskResult)
        assert result.id is not None
        assert result.status == ResultStatus.NEW
        assert result.args == (1, 2)
        assert result.kwargs == {"key": "value"}
        assert result.backend == "default"

    def test_get_result_returns_task_status(self, backend, sample_task):
        """get_result retrieves current task state."""
        enqueue_result = backend.enqueue(sample_task, args=(1, 2), kwargs={})

        retrieved = backend.get_result(enqueue_result.id)
        assert retrieved.id == enqueue_result.id
        assert retrieved.status == ResultStatus.NEW

    def test_get_result_with_completed_task(self, backend):
        """Completed tasks include result value."""
        task = Task.objects.create(
            task_path="tests.conftest.add_numbers",
            status=TaskStatus.COMPLETE,
            args_json=[1, 2],
            kwargs_json={},
            result_json=3,
        )

        result = backend.get_result(str(task.id))
        assert result.status == ResultStatus.COMPLETE
        assert result._result == 3

    def test_get_result_with_running_task(self, backend):
        """Running tasks show RUNNING status."""
        task = Task.objects.create(
            task_path="tests.conftest.add_numbers",
            status=TaskStatus.RUNNING,
            args_json=[],
            kwargs_json={},
        )

        result = backend.get_result(str(task.id))
        assert result.status == ResultStatus.RUNNING

    def test_get_result_with_failed_task(self, backend):
        """Failed tasks include error information."""
        task = Task.objects.create(
            task_path="tests.conftest.add_numbers",
            status=TaskStatus.FAILED,
            args_json=[],
            kwargs_json={},
            error_message="Something went wrong",
        )

        result = backend.get_result(str(task.id))
        assert result.status == ResultStatus.FAILED
        assert result._exception is not None

    def test_get_result_with_claimed_task(self, backend):
        """Claimed tasks show NEW status."""
        task = Task.objects.create(
            task_path="tests.conftest.add_numbers",
            status=TaskStatus.CLAIMED,
            args_json=[],
            kwargs_json={},
        )

        result = backend.get_result(str(task.id))
        assert result.status == ResultStatus.NEW

    def test_get_result_not_found(self, backend):
        """Missing task raises KeyError."""
        with pytest.raises(KeyError):
            backend.get_result(str(uuid.uuid4()))

    def test_close_does_not_raise(self, backend):
        """close() method completes without error."""
        backend.close()  # Should not raise

    def test_task_path_includes_module(self, backend, sample_task):
        """Task path includes full module path."""
        result = backend.enqueue(sample_task, args=(1, 2), kwargs={})

        db_task = Task.objects.get(id=result.id)
        assert "add_numbers" in db_task.task_path
        assert "." in db_task.task_path  # Has module prefix


@pytest.mark.django_db
class TestTaskResult:
    """Test TaskResult class."""

    def test_result_property_raises_if_not_complete(self):
        """result property raises if task not complete."""
        result = TaskResult(
            task=None,
            id="123",
            status=ResultStatus.NEW,
            args=(),
            kwargs={},
            backend="default",
        )

        with pytest.raises(ValueError, match="not completed"):
            _ = result.result

    def test_result_property_returns_value_if_complete(self):
        """result property returns value if complete."""
        result = TaskResult(
            task=None,
            id="123",
            status=ResultStatus.COMPLETE,
            args=(),
            kwargs={},
            backend="default",
        )
        result._result = 42

        assert result.result == 42

    def test_exception_property(self):
        """exception property returns stored exception."""
        result = TaskResult(
            task=None,
            id="123",
            status=ResultStatus.FAILED,
            args=(),
            kwargs={},
            backend="default",
        )
        result._exception = ValueError("test error")

        assert isinstance(result.exception, ValueError)
