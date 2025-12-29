"""Pytest fixtures for django_bellhop tests."""

import os
import sys

import django
import pytest

# Add src to path for imports
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

# Configure Django settings
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tests.settings")
django.setup()


from django_bellhop.backend import PGNotifyBackend
from django_bellhop.claiming import TaskClaimer
from django_bellhop.models import Task, TaskStatus


# Sample task functions for testing
def add_numbers(a: int, b: int) -> int:
    """Simple task that adds two numbers."""
    return a + b


def multiply_numbers(a: int, b: int) -> int:
    """Simple task that multiplies two numbers."""
    return a * b


def failing_task():
    """Task that always fails."""
    raise ValueError("Intentional failure")


def slow_task(duration: float = 1.0) -> str:
    """Task that takes time to complete."""
    import time

    time.sleep(duration)
    return "done"


class MockTask:
    """Mock task object for testing."""

    def __init__(self, func, priority=0):
        self.func = func
        self.priority = priority


@pytest.fixture
def sample_task():
    """A simple task for testing."""
    return MockTask(add_numbers)


@pytest.fixture
def multiply_task():
    """A multiply task for testing."""
    return MockTask(multiply_numbers)


@pytest.fixture
def fail_task():
    """A task that always fails."""
    return MockTask(failing_task)


@pytest.fixture
def backend():
    """Configured PGNotifyBackend instance."""
    backend = PGNotifyBackend(
        options={
            "queue_name": "test",
            "max_attempts": 3,
        }
    )
    backend.alias = "default"
    return backend


@pytest.fixture
def claimer():
    """TaskClaimer instance."""
    return TaskClaimer(worker_id="test-worker-1")


@pytest.fixture
def db_task(db):
    """Create a pending task in database."""
    return Task.objects.create(
        task_path="tests.conftest.add_numbers",
        queue_name="default",
        status=TaskStatus.PENDING,
        args_json=[1, 2],
        kwargs_json={},
    )
