"""Tests for TaskClaimer."""

from datetime import timedelta

import pytest
from django.utils import timezone

from django_bellhop.claiming import TaskClaimer
from django_bellhop.models import Task, TaskStatus


@pytest.mark.django_db
class TestTaskClaimer:
    """Test atomic task claiming with SKIP LOCKED."""

    def test_init_with_default_worker_id(self):
        """Claimer generates default worker ID."""
        claimer = TaskClaimer()
        assert claimer.worker_id is not None
        assert "-" in claimer.worker_id  # hostname-pid format

    def test_init_with_custom_worker_id(self):
        """Claimer accepts custom worker ID."""
        claimer = TaskClaimer(worker_id="custom-worker")
        assert claimer.worker_id == "custom-worker"

    def test_claim_next_returns_pending_task(self):
        """claim_next returns a pending task."""
        task = Task.objects.create(
            task_path="myapp.tasks.do_thing",
            status=TaskStatus.PENDING,
            queue_name="default",
            args_json=[],
            kwargs_json={},
        )
        claimer = TaskClaimer(worker_id="test-worker-1")

        claimed = claimer.claim_next(["default"])

        assert len(claimed) == 1
        assert claimed[0].id == task.id

    def test_claim_next_updates_status(self):
        """Claimed task status changes to CLAIMED."""
        Task.objects.create(
            task_path="myapp.tasks.do_thing",
            status=TaskStatus.PENDING,
            queue_name="default",
        )
        claimer = TaskClaimer(worker_id="test-worker-1")

        claimer.claim_next(["default"])

        task = Task.objects.first()
        assert task.status == TaskStatus.CLAIMED
        assert task.claimed_by == "test-worker-1"
        assert task.claimed_at is not None

    def test_claim_next_increments_attempt_count(self):
        """Claiming increments attempt_count."""
        Task.objects.create(
            task_path="myapp.tasks.do_thing",
            status=TaskStatus.PENDING,
            queue_name="default",
            attempt_count=0,
        )
        claimer = TaskClaimer(worker_id="test-worker-1")

        claimed = claimer.claim_next(["default"])

        assert claimed[0].attempt_count == 1

    def test_claim_next_respects_priority(self):
        """Higher priority tasks are claimed first."""
        Task.objects.create(
            task_path="myapp.tasks.low",
            status=TaskStatus.PENDING,
            queue_name="default",
            priority=0,
        )
        high = Task.objects.create(
            task_path="myapp.tasks.high",
            status=TaskStatus.PENDING,
            queue_name="default",
            priority=10,
        )
        claimer = TaskClaimer(worker_id="test-worker-1")

        claimed = claimer.claim_next(["default"], batch_size=1)

        assert claimed[0].id == high.id

    def test_claim_next_respects_creation_order(self):
        """Same priority tasks are claimed by creation order."""
        first = Task.objects.create(
            task_path="myapp.tasks.first",
            status=TaskStatus.PENDING,
            queue_name="default",
            priority=0,
        )
        Task.objects.create(
            task_path="myapp.tasks.second",
            status=TaskStatus.PENDING,
            queue_name="default",
            priority=0,
        )
        claimer = TaskClaimer(worker_id="test-worker-1")

        claimed = claimer.claim_next(["default"], batch_size=1)

        assert claimed[0].id == first.id

    def test_claim_next_respects_scheduled_time(self):
        """Tasks scheduled for future are not claimed."""
        Task.objects.create(
            task_path="myapp.tasks.future",
            status=TaskStatus.PENDING,
            queue_name="default",
            scheduled_for=timezone.now() + timedelta(hours=1),
        )
        ready_task = Task.objects.create(
            task_path="myapp.tasks.ready",
            status=TaskStatus.PENDING,
            queue_name="default",
            scheduled_for=timezone.now() - timedelta(minutes=1),
        )
        claimer = TaskClaimer(worker_id="test-worker-1")

        claimed = claimer.claim_next(["default"])

        assert len(claimed) == 1
        assert claimed[0].id == ready_task.id

    def test_claim_next_respects_queue_filter(self):
        """Only tasks from specified queues are claimed."""
        Task.objects.create(
            task_path="myapp.tasks.other",
            status=TaskStatus.PENDING,
            queue_name="other_queue",
        )
        correct = Task.objects.create(
            task_path="myapp.tasks.correct",
            status=TaskStatus.PENDING,
            queue_name="my_queue",
        )
        claimer = TaskClaimer(worker_id="test-worker-1")

        claimed = claimer.claim_next(["my_queue"])

        assert len(claimed) == 1
        assert claimed[0].id == correct.id

    def test_claim_next_multiple_queues(self):
        """Can claim from multiple queues."""
        task1 = Task.objects.create(
            task_path="myapp.tasks.q1",
            status=TaskStatus.PENDING,
            queue_name="queue1",
        )
        task2 = Task.objects.create(
            task_path="myapp.tasks.q2",
            status=TaskStatus.PENDING,
            queue_name="queue2",
        )
        claimer = TaskClaimer(worker_id="test-worker-1")

        claimed = claimer.claim_next(["queue1", "queue2"], batch_size=2)

        assert len(claimed) == 2
        claimed_ids = {t.id for t in claimed}
        assert task1.id in claimed_ids
        assert task2.id in claimed_ids

    def test_claim_next_skips_exhausted_attempts(self):
        """Tasks that exceeded max_attempts are not claimed."""
        Task.objects.create(
            task_path="myapp.tasks.exhausted",
            status=TaskStatus.PENDING,
            queue_name="default",
            attempt_count=3,
            max_attempts=3,
        )
        claimer = TaskClaimer(worker_id="test-worker-1")

        claimed = claimer.claim_next(["default"])

        assert len(claimed) == 0

    def test_claim_next_skips_already_claimed(self):
        """Already claimed tasks are not re-claimed."""
        Task.objects.create(
            task_path="myapp.tasks.claimed",
            status=TaskStatus.CLAIMED,
            queue_name="default",
        )
        claimer = TaskClaimer(worker_id="test-worker-1")

        claimed = claimer.claim_next(["default"])

        assert len(claimed) == 0

    def test_claim_next_skips_running(self):
        """Running tasks are not claimed."""
        Task.objects.create(
            task_path="myapp.tasks.running",
            status=TaskStatus.RUNNING,
            queue_name="default",
        )
        claimer = TaskClaimer(worker_id="test-worker-1")

        claimed = claimer.claim_next(["default"])

        assert len(claimed) == 0

    def test_claim_next_empty_queue_list(self):
        """Empty queue list returns empty result."""
        Task.objects.create(
            task_path="myapp.tasks.test",
            status=TaskStatus.PENDING,
            queue_name="default",
        )
        claimer = TaskClaimer(worker_id="test-worker-1")

        claimed = claimer.claim_next([])

        assert len(claimed) == 0

    def test_batch_claiming(self):
        """claim_next respects batch_size parameter."""
        for i in range(5):
            Task.objects.create(
                task_path=f"myapp.tasks.task_{i}",
                status=TaskStatus.PENDING,
                queue_name="default",
            )
        claimer = TaskClaimer(worker_id="test-worker-1")

        claimed = claimer.claim_next(["default"], batch_size=3)

        assert len(claimed) == 3

    def test_claim_specific_success(self):
        """claim_specific claims exact task by ID."""
        task = Task.objects.create(
            task_path="myapp.tasks.specific",
            status=TaskStatus.PENDING,
            queue_name="default",
        )
        claimer = TaskClaimer(worker_id="test-worker-1")

        claimed = claimer.claim_specific(str(task.id))

        assert claimed is not None
        assert claimed.id == task.id
        assert claimed.status == TaskStatus.CLAIMED
        assert claimed.claimed_by == "test-worker-1"

    def test_claim_specific_already_claimed(self):
        """claim_specific returns None if task already claimed."""
        task = Task.objects.create(
            task_path="myapp.tasks.taken",
            status=TaskStatus.CLAIMED,
            queue_name="default",
        )
        claimer = TaskClaimer(worker_id="test-worker-1")

        claimed = claimer.claim_specific(str(task.id))

        assert claimed is None

    def test_claim_specific_not_found(self):
        """claim_specific returns None if task not found."""
        import uuid

        claimer = TaskClaimer(worker_id="test-worker-1")

        claimed = claimer.claim_specific(str(uuid.uuid4()))

        assert claimed is None

    def test_claim_specific_future_scheduled(self):
        """claim_specific returns None if task scheduled for future."""
        task = Task.objects.create(
            task_path="myapp.tasks.future",
            status=TaskStatus.PENDING,
            queue_name="default",
            scheduled_for=timezone.now() + timedelta(hours=1),
        )
        claimer = TaskClaimer(worker_id="test-worker-1")

        claimed = claimer.claim_specific(str(task.id))

        assert claimed is None

    def test_release_returns_to_pending(self):
        """release returns task to pending status."""
        task = Task.objects.create(
            task_path="myapp.tasks.test",
            status=TaskStatus.CLAIMED,
            queue_name="default",
            claimed_by="test-worker-1",
            claimed_at=timezone.now(),
        )
        claimer = TaskClaimer(worker_id="test-worker-1")

        claimer.release(task)

        task.refresh_from_db()
        assert task.status == TaskStatus.PENDING
        assert task.claimed_at is None
        assert task.claimed_by == ""

    def test_release_only_releases_claimed(self):
        """release only affects CLAIMED status tasks."""
        task = Task.objects.create(
            task_path="myapp.tasks.test",
            status=TaskStatus.RUNNING,
            queue_name="default",
        )
        claimer = TaskClaimer(worker_id="test-worker-1")

        claimer.release(task)

        task.refresh_from_db()
        assert task.status == TaskStatus.RUNNING  # Unchanged
