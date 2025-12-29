"""Django app configuration for django_bellhop."""

from django.apps import AppConfig


class DjangoBellhopConfig(AppConfig):
    """Django Bellhop application configuration."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "django_bellhop"
    verbose_name = "Django Bellhop"

    def ready(self):
        """Perform initialization when the app is ready."""
        from django.conf import settings

        # Optional: Auto-discover tasks.py in installed apps
        if getattr(settings, "TASKS_AUTODISCOVER", True):
            self.autodiscover_tasks()

    def autodiscover_tasks(self):
        """Auto-discover task modules in installed apps."""
        from django.utils.module_loading import autodiscover_modules

        autodiscover_modules("tasks")
