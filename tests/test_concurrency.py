"""Concurrency tests for race condition prevention."""

from concurrent.futures import ThreadPoolExecutor, as_completed

import pytest

from django_bellhop.claiming import TaskClaimer
from django_bellhop.models import Task, TaskStatus


@pytest.mark.django_db(transaction=True)
class TestConcurrentClaiming:
    """Test that SKIP LOCKED prevents double-claiming."""

    def test_concurrent_workers_no_double_claim(self):
        """Multiple workers cannot claim the same task."""
        # Create single task
        task = Task.objects.create(
            task_path="myapp.tasks.single",
            status=TaskStatus.PENDING,
            queue_name="default",
        )

        def worker_claim(worker_num):
            claimer = TaskClaimer(worker_id=f"worker-{worker_num}")
            claimed = claimer.claim_next(["default"])
            return worker_num, claimed

        # Race 10 workers
        with ThreadPoolExecutor(max_workers=10) as executor:
            futures = [executor.submit(worker_claim, i) for i in range(10)]
            results = [f.result() for f in as_completed(futures)]

        # Exactly one worker should succeed
        successful = [r for r in results if r[1]]
        assert len(successful) == 1

        # Task should be claimed exactly once
        task.refresh_from_db()
        assert task.status == TaskStatus.CLAIMED
        assert task.attempt_count == 1

    def test_concurrent_batch_claims_no_overlap(self):
        """Batch claims don't return overlapping tasks."""
        # Create 10 tasks
        for i in range(10):
            Task.objects.create(
                task_path=f"myapp.tasks.task_{i}",
                status=TaskStatus.PENDING,
                queue_name="default",
            )

        def worker_batch_claim(worker_num):
            claimer = TaskClaimer(worker_id=f"worker-{worker_num}")
            claimed = claimer.claim_next(["default"], batch_size=5)
            return [str(t.id) for t in claimed]

        # Race 5 workers, each trying to claim 5
        with ThreadPoolExecutor(max_workers=5) as executor:
            futures = [executor.submit(worker_batch_claim, i) for i in range(5)]
            all_claimed_ids = []
            for f in as_completed(futures):
                all_claimed_ids.extend(f.result())

        # All 10 tasks should be claimed, no duplicates
        assert len(all_claimed_ids) == 10
        assert len(set(all_claimed_ids)) == 10  # No duplicates

    def test_concurrent_specific_claims(self):
        """Multiple workers claiming same specific task."""
        task = Task.objects.create(
            task_path="myapp.tasks.specific",
            status=TaskStatus.PENDING,
            queue_name="default",
        )
        task_id = str(task.id)

        def worker_specific_claim(worker_num):
            claimer = TaskClaimer(worker_id=f"worker-{worker_num}")
            claimed = claimer.claim_specific(task_id)
            return worker_num, claimed

        # Race 10 workers on same task
        with ThreadPoolExecutor(max_workers=10) as executor:
            futures = [executor.submit(worker_specific_claim, i) for i in range(10)]
            results = [f.result() for f in as_completed(futures)]

        # Exactly one should succeed
        successful = [r for r in results if r[1] is not None]
        assert len(successful) == 1

    def test_high_contention_many_tasks_many_workers(self):
        """High contention scenario with many tasks and workers."""
        # Create 100 tasks
        task_ids = []
        for i in range(100):
            task = Task.objects.create(
                task_path=f"myapp.tasks.task_{i}",
                status=TaskStatus.PENDING,
                queue_name="default",
            )
            task_ids.append(str(task.id))

        claimed_by_worker = {}

        def worker_claim_loop(worker_num):
            claimer = TaskClaimer(worker_id=f"worker-{worker_num}")
            worker_claimed = []
            while True:
                claimed = claimer.claim_next(["default"], batch_size=5)
                if not claimed:
                    break
                worker_claimed.extend([str(t.id) for t in claimed])
            return worker_num, worker_claimed

        # 20 workers competing for 100 tasks
        with ThreadPoolExecutor(max_workers=20) as executor:
            futures = [executor.submit(worker_claim_loop, i) for i in range(20)]
            for f in as_completed(futures):
                worker_num, claimed_ids = f.result()
                claimed_by_worker[worker_num] = claimed_ids

        # All 100 tasks should be claimed exactly once
        all_claimed = []
        for worker_claimed in claimed_by_worker.values():
            all_claimed.extend(worker_claimed)

        assert len(all_claimed) == 100
        assert len(set(all_claimed)) == 100  # No duplicates

    def test_mixed_queues_concurrent_claims(self):
        """Concurrent claims across different queues."""
        # Create tasks in different queues
        for i in range(5):
            Task.objects.create(
                task_path=f"myapp.tasks.q1_task_{i}",
                status=TaskStatus.PENDING,
                queue_name="queue1",
            )
            Task.objects.create(
                task_path=f"myapp.tasks.q2_task_{i}",
                status=TaskStatus.PENDING,
                queue_name="queue2",
            )

        def worker_claim_queue(args):
            worker_num, queue = args
            claimer = TaskClaimer(worker_id=f"worker-{worker_num}")
            claimed = claimer.claim_next([queue], batch_size=10)
            return queue, [str(t.id) for t in claimed]

        # Workers for each queue
        with ThreadPoolExecutor(max_workers=10) as executor:
            futures = []
            for i in range(5):
                futures.append(executor.submit(worker_claim_queue, (i, "queue1")))
                futures.append(executor.submit(worker_claim_queue, (i + 5, "queue2")))

            queue1_claimed = []
            queue2_claimed = []
            for f in as_completed(futures):
                queue, claimed_ids = f.result()
                if queue == "queue1":
                    queue1_claimed.extend(claimed_ids)
                else:
                    queue2_claimed.extend(claimed_ids)

        # Each queue should have all its tasks claimed exactly once
        assert len(queue1_claimed) == 5
        assert len(set(queue1_claimed)) == 5
        assert len(queue2_claimed) == 5
        assert len(set(queue2_claimed)) == 5


@pytest.mark.django_db(transaction=True)
class TestConcurrentStatusUpdates:
    """Test concurrent status updates don't cause issues."""

    def test_claim_and_complete_concurrent(self):
        """Claiming and completing tasks concurrently."""
        # Create tasks
        for i in range(20):
            Task.objects.create(
                task_path=f"myapp.tasks.task_{i}",
                status=TaskStatus.PENDING,
                queue_name="default",
            )

        def worker_process(worker_num):
            from django.utils import timezone

            claimer = TaskClaimer(worker_id=f"worker-{worker_num}")
            completed = 0
            while True:
                claimed = claimer.claim_next(["default"], batch_size=1)
                if not claimed:
                    break
                task = claimed[0]
                # Simulate work
                task.status = TaskStatus.COMPLETE
                task.result_json = {"worker": worker_num}
                task.completed_at = timezone.now()
                task.save()
                completed += 1
            return completed

        with ThreadPoolExecutor(max_workers=5) as executor:
            futures = [executor.submit(worker_process, i) for i in range(5)]
            total_completed = sum(f.result() for f in as_completed(futures))

        assert total_completed == 20

        # All tasks should be complete
        pending = Task.objects.filter(status=TaskStatus.PENDING).count()
        complete = Task.objects.filter(status=TaskStatus.COMPLETE).count()
        assert pending == 0
        assert complete == 20
