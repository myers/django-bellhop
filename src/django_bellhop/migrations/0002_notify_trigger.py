"""Migration to add PostgreSQL NOTIFY trigger for task notification."""

from django.db import migrations


class Migration(migrations.Migration):
    """Add PostgreSQL trigger for NOTIFY on task insert."""

    dependencies = [
        ("django_bellhop", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(
            sql="""
                -- Function to send NOTIFY on new pending tasks
                CREATE OR REPLACE FUNCTION django_bellhop_notify()
                RETURNS TRIGGER AS $$
                BEGIN
                    -- Only notify on new pending tasks
                    IF NEW.status = 'pending' THEN
                        PERFORM pg_notify(
                            'django_bellhop_' || NEW.queue_name,
                            json_build_object(
                                'task_id', NEW.id::text,
                                'queue', NEW.queue_name,
                                'priority', NEW.priority,
                                'task_path', NEW.task_path
                            )::text
                        );
                    END IF;
                    RETURN NEW;
                END;
                $$ LANGUAGE plpgsql;

                -- Trigger to call the function on INSERT
                CREATE TRIGGER task_notify_trigger
                    AFTER INSERT ON django_bellhop_task
                    FOR EACH ROW
                    EXECUTE FUNCTION django_bellhop_notify();

                -- Partial index for efficient claim queries on pending tasks
                CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_task_claimable
                    ON django_bellhop_task (queue_name, scheduled_for, priority DESC, created_at)
                    WHERE status = 'pending';
            """,
            reverse_sql="""
                DROP TRIGGER IF EXISTS task_notify_trigger ON django_bellhop_task;
                DROP FUNCTION IF EXISTS django_bellhop_notify();
                DROP INDEX IF EXISTS idx_task_claimable;
            """,
        ),
    ]
