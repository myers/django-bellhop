"""Integration tests for full task lifecycle."""

import pytest
from django.utils.module_loading import import_string

from django_bellhop.backend import PGNotifyBackend, ResultStatus
from django_bellhop.claiming import TaskClaimer
from django_bellhop.models import Task, TaskStatus


@pytest.mark.django_db
class TestEndToEndExecution:
    """Full task lifecycle tests."""

    def test_full_task_lifecycle(self):
        """Task flows from enqueue -> claim -> execute -> complete."""
        backend = PGNotifyBackend(options={"queue_name": "test"})
        backend.alias = "default"
        claimer = TaskClaimer(worker_id="test-worker")

        # 1. Enqueue - using a function directly
        from tests.conftest import add_numbers

        class MockTask:
            func = add_numbers

        result = backend.enqueue(MockTask(), args=(5, 3), kwargs={})
        task_id = result.id

        # 2. Verify pending
        db_task = Task.objects.get(id=task_id)
        assert db_task.status == TaskStatus.PENDING

        # 3. Claim
        claimed = claimer.claim_next(["test"])
        assert len(claimed) == 1
        claimed_task = claimed[0]
        assert str(claimed_task.id) == task_id

        # 4. Execute
        func = import_string(claimed_task.task_path)
        result_value = func(*claimed_task.args_json, **claimed_task.kwargs_json)
        assert result_value == 8

        # 5. Update status
        claimed_task.status = TaskStatus.COMPLETE
        claimed_task.result_json = result_value
        claimed_task.save()

        # 6. Verify complete
        final = backend.get_result(task_id)
        assert final.status == ResultStatus.COMPLETE
        assert final._result == 8

    def test_failed_task_captures_error(self):
        """Failed tasks store error information."""
        backend = PGNotifyBackend(options={"queue_name": "test"})
        backend.alias = "default"
        claimer = TaskClaimer(worker_id="test-worker")

        from tests.conftest import failing_task

        class MockTask:
            func = failing_task

        result = backend.enqueue(MockTask(), args=(), kwargs={})

        claimed = claimer.claim_next(["test"])
        task = claimed[0]

        # Execute and expect failure
        func = import_string(task.task_path)
        try:
            func(*task.args_json, **task.kwargs_json)
        except ValueError as e:
            task.status = TaskStatus.FAILED
            task.error_message = str(e)
            task.save()

        # Verify error captured
        task.refresh_from_db()
        assert task.status == TaskStatus.FAILED
        assert "Intentional failure" in task.error_message

    def test_multiple_queues_isolation(self):
        """Tasks in different queues are isolated."""
        backend = PGNotifyBackend(options={"queue_name": "default"})
        backend.alias = "default"
        claimer = TaskClaimer(worker_id="test-worker")

        from tests.conftest import add_numbers, multiply_numbers

        class AddTask:
            func = add_numbers

        class MultiplyTask:
            func = multiply_numbers

        backend.enqueue(AddTask(), args=(1, 1), kwargs={}, queue_name="queue_a")
        backend.enqueue(MultiplyTask(), args=(2, 2), kwargs={}, queue_name="queue_b")

        # Only claim from queue_a
        claimed = claimer.claim_next(["queue_a"])

        assert len(claimed) == 1
        assert "add_numbers" in claimed[0].task_path

        # queue_b task still pending
        queue_b_tasks = Task.objects.filter(
            queue_name="queue_b", status=TaskStatus.PENDING
        )
        assert queue_b_tasks.count() == 1

    def test_priority_ordering(self):
        """High priority tasks are processed before low priority."""
        backend = PGNotifyBackend(options={"queue_name": "test"})
        backend.alias = "default"
        claimer = TaskClaimer(worker_id="test-worker")

        from tests.conftest import add_numbers

        class MockTask:
            func = add_numbers

        # Enqueue low priority first
        backend.enqueue(MockTask(), args=(1, 1), kwargs={}, priority=-10)
        # Enqueue high priority second
        backend.enqueue(MockTask(), args=(2, 2), kwargs={}, priority=10)
        # Enqueue medium priority last
        backend.enqueue(MockTask(), args=(3, 3), kwargs={}, priority=0)

        # Claim one at a time
        first = claimer.claim_next(["test"], batch_size=1)[0]
        assert first.args_json == [2, 2]  # High priority

        second = claimer.claim_next(["test"], batch_size=1)[0]
        assert second.args_json == [3, 3]  # Medium priority

        third = claimer.claim_next(["test"], batch_size=1)[0]
        assert third.args_json == [1, 1]  # Low priority

    def test_retry_on_failure(self):
        """Failed tasks can be retried."""
        backend = PGNotifyBackend(options={"queue_name": "test", "max_attempts": 3})
        backend.alias = "default"
        claimer = TaskClaimer(worker_id="test-worker")

        from tests.conftest import add_numbers

        class MockTask:
            func = add_numbers

        result = backend.enqueue(MockTask(), args=(1, 2), kwargs={})
        task_id = result.id

        # First attempt - fail
        task = claimer.claim_next(["test"])[0]
        task.status = TaskStatus.FAILED
        task.error_message = "Temporary error"
        task.save()

        # Retry - set back to pending
        task.status = TaskStatus.PENDING
        task.save()

        # Second attempt - claim again
        task = claimer.claim_next(["test"])[0]
        assert task.attempt_count == 2

        # This time succeed
        task.status = TaskStatus.COMPLETE
        task.result_json = 3
        task.save()

        final = backend.get_result(task_id)
        assert final.status == ResultStatus.COMPLETE
        assert final._result == 3

    def test_max_attempts_prevents_infinite_retry(self):
        """Tasks stop being claimed after max_attempts."""
        backend = PGNotifyBackend(options={"queue_name": "test", "max_attempts": 2})
        backend.alias = "default"
        claimer = TaskClaimer(worker_id="test-worker")

        from tests.conftest import add_numbers

        class MockTask:
            func = add_numbers

        backend.enqueue(MockTask(), args=(1, 2), kwargs={})

        # First attempt
        task = claimer.claim_next(["test"])[0]
        task.status = TaskStatus.PENDING
        task.save()

        # Second attempt
        task = claimer.claim_next(["test"])[0]
        task.status = TaskStatus.PENDING
        task.save()

        # Third attempt - should not be claimed (attempt_count = 2, max = 2)
        task.refresh_from_db()
        assert task.attempt_count == 2
        claimed = claimer.claim_next(["test"])
        assert len(claimed) == 0


@pytest.mark.django_db
class TestTaskMetadata:
    """Test task metadata and timestamps."""

    def test_task_records_worker_id(self):
        """Claimed tasks record which worker claimed them."""
        Task.objects.create(
            task_path="myapp.tasks.test",
            status=TaskStatus.PENDING,
            queue_name="default",
        )
        claimer = TaskClaimer(worker_id="worker-123")

        claimed = claimer.claim_next(["default"])[0]

        assert claimed.claimed_by == "worker-123"

    def test_task_records_timestamps(self):
        """Tasks record timing information."""
        from django.utils import timezone

        before = timezone.now()

        task = Task.objects.create(
            task_path="myapp.tasks.test",
            status=TaskStatus.PENDING,
            queue_name="default",
        )
        claimer = TaskClaimer(worker_id="test-worker")

        claimed = claimer.claim_next(["default"])[0]

        after = timezone.now()

        # claimed_at should be set
        assert claimed.claimed_at is not None
        assert before <= claimed.claimed_at <= after

    def test_result_preserved_after_completion(self):
        """Task results are preserved in the database."""
        backend = PGNotifyBackend(options={"queue_name": "test"})
        backend.alias = "default"

        task = Task.objects.create(
            task_path="tests.conftest.add_numbers",
            status=TaskStatus.COMPLETE,
            queue_name="test",
            args_json=[10, 20],
            kwargs_json={},
            result_json=30,
        )

        result = backend.get_result(str(task.id))

        assert result._result == 30
        assert result.args == (10, 20)
