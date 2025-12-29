# Django Bellhop

A PostgreSQL NOTIFY/LISTEN backend for Django's task framework that combines database tables for durability with PostgreSQL's native pub/sub for instant worker notification.

## Features

- **Low latency**: Sub-millisecond task pickup using PostgreSQL NOTIFY/LISTEN
- **Simplicity**: No Redis/RabbitMQ infrastructure - just PostgreSQL
- **Reliability**: Database-backed durability with transactional guarantees
- **Observability**: Full task history queryable via SQL/Django ORM
- **Atomic claiming**: Uses `SELECT FOR UPDATE SKIP LOCKED` to prevent double-claiming

## Requirements

- Python 3.10+
- Django 5.0+
- PostgreSQL 12+
- psycopg 3.1+

## Installation

```bash
pip install django-bellhop
```

## Quick Start

1. Add `django_bellhop` to your `INSTALLED_APPS`:

```python
INSTALLED_APPS = [
    # ...
    "django_bellhop",
]
```

2. Configure the task backend:

```python
TASKS = {
    "default": {
        "BACKEND": "django_bellhop.backend.PGNotifyBackend",
        "OPTIONS": {
            "queue_name": "default",
            "max_attempts": 3,
            "result_ttl": 86400,
        },
    },
}
```

3. Run migrations:

```bash
python manage.py migrate django_bellhop
```

4. Define a task:

```python
from django.tasks import task

@task
def send_email(to: str, subject: str, body: str) -> bool:
    # Your email sending logic
    return True
```

5. Enqueue a task:

```python
result = send_email.enqueue("user@example.com", "Hello", "World")
print(f"Task ID: {result.id}")
```

6. Start a worker:

```bash
python manage.py pg_worker --queues default --concurrency 4
```

## Configuration Options

| Option | Default | Description |
|--------|---------|-------------|
| `queue_name` | `"default"` | Default queue for tasks |
| `max_attempts` | `3` | Maximum retry attempts |
| `result_ttl` | `86400` | Result retention time (seconds) |

## Worker Options

```bash
python manage.py pg_worker --help
```

| Option | Default | Description |
|--------|---------|-------------|
| `--queues` | `["default"]` | Queue names to process |
| `--concurrency` | `4` | Number of concurrent task executors |
| `--poll-interval` | `60` | Fallback polling interval (seconds) |
| `--batch-size` | `10` | Max tasks to claim per poll cycle |

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        Django Application                        │
├─────────────────────────────────────────────────────────────────┤
│  @task decorator  →  PGNotifyBackend.enqueue()                  │
│                            │                                     │
│                            ▼                                     │
│  ┌─────────────────────────────────────────────────────────────┐│
│  │                    PostgreSQL Database                       ││
│  │  ┌───────────────┐    ┌──────────────────────────────────┐  ││
│  │  │  tasks_task   │    │  NOTIFY django_tasks_new         │  ││
│  │  │  (durable)    │───▶│  payload: {task_id, queue, pri}  │  ││
│  │  └───────────────┘    └──────────────────────────────────┘  ││
│  │         │                           │                        ││
│  │         │     SELECT FOR UPDATE     │  LISTEN                ││
│  │         │       SKIP LOCKED         │                        ││
│  │         ▼                           ▼                        ││
│  │  ┌─────────────────────────────────────────────────────────┐││
│  │  │              Worker Process (pg_worker)                  │││
│  │  │  - Async LISTEN loop (psycopg3)                         │││
│  │  │  - Claims tasks with row locking                        │││
│  │  │  - Executes task function                               │││
│  │  │  - Updates result/status                                │││
│  │  └─────────────────────────────────────────────────────────┘││
│  └─────────────────────────────────────────────────────────────┘│
└─────────────────────────────────────────────────────────────────┘
```

## License

MIT License
