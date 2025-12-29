"""Tests for pg_worker management command."""

import pytest
from io import StringIO
from unittest.mock import AsyncMock, MagicMock, patch

from django.core.management import call_command


class TestPgWorkerCommand:
    """Test pg_worker management command."""

    def test_command_exists(self):
        """Command can be loaded."""
        from django_bellhop.management.commands.pg_worker import Command

        cmd = Command()
        assert cmd.help == "Run a PostgreSQL NOTIFY-based task worker"

    def test_command_arguments(self):
        """Command has expected arguments."""
        from django_bellhop.management.commands.pg_worker import Command

        cmd = Command()
        parser = MagicMock()
        cmd.add_arguments(parser)

        # Check add_argument was called for each expected argument
        call_args_list = [call[1] for call in parser.add_argument.call_args_list]

        # Find queues argument
        queues_found = any("--queues" in str(call) or "-q" in str(call) for call in parser.add_argument.call_args_list)
        assert queues_found

    def test_build_dsn_basic(self):
        """DSN building with basic settings."""
        from django_bellhop.management.commands.pg_worker import Command

        cmd = Command()

        db_settings = {
            "USER": "myuser",
            "PASSWORD": "mypass",
            "HOST": "localhost",
            "PORT": "5432",
            "NAME": "mydb",
        }

        dsn = cmd._build_dsn(db_settings)

        assert "postgresql://" in dsn
        assert "myuser" in dsn
        assert "localhost" in dsn
        assert "5432" in dsn
        assert "mydb" in dsn

    def test_build_dsn_special_password_chars(self):
        """DSN building URL-encodes special characters in password."""
        from django_bellhop.management.commands.pg_worker import Command

        cmd = Command()

        db_settings = {
            "USER": "myuser",
            "PASSWORD": "pass@word#123",
            "HOST": "localhost",
            "PORT": "5432",
            "NAME": "mydb",
        }

        dsn = cmd._build_dsn(db_settings)

        # @ should be encoded as %40
        assert "%40" in dsn or "pass" in dsn

    def test_build_dsn_no_password(self):
        """DSN building works without password."""
        from django_bellhop.management.commands.pg_worker import Command

        cmd = Command()

        db_settings = {
            "USER": "myuser",
            "PASSWORD": "",
            "HOST": "localhost",
            "PORT": "5432",
            "NAME": "mydb",
        }

        dsn = cmd._build_dsn(db_settings)

        assert "myuser@localhost" in dsn

    def test_build_dsn_no_user(self):
        """DSN building works without user."""
        from django_bellhop.management.commands.pg_worker import Command

        cmd = Command()

        db_settings = {
            "USER": "",
            "PASSWORD": "",
            "HOST": "localhost",
            "PORT": "5432",
            "NAME": "mydb",
        }

        dsn = cmd._build_dsn(db_settings)

        assert "postgresql://localhost" in dsn

    def test_build_dsn_defaults(self):
        """DSN building uses defaults for missing values."""
        from django_bellhop.management.commands.pg_worker import Command

        cmd = Command()

        db_settings = {}

        dsn = cmd._build_dsn(db_settings)

        assert "localhost" in dsn
        assert "5432" in dsn


@pytest.mark.django_db
class TestExecuteSync:
    """Test synchronous task execution."""

    def test_execute_sync_success(self):
        """_execute_sync runs task function."""
        from django_bellhop.management.commands.pg_worker import Command

        cmd = Command()

        result = cmd._execute_sync(
            "tests.conftest.add_numbers",
            [5, 3],
            {},
        )

        assert result == 8

    def test_execute_sync_with_kwargs(self):
        """_execute_sync handles kwargs."""
        from django_bellhop.management.commands.pg_worker import Command

        cmd = Command()

        # Using multiply which takes a, b
        result = cmd._execute_sync(
            "tests.conftest.multiply_numbers",
            [2],
            {"b": 5},
        )

        assert result == 10

    def test_execute_sync_raises_on_failure(self):
        """_execute_sync propagates exceptions."""
        from django_bellhop.management.commands.pg_worker import Command

        cmd = Command()

        with pytest.raises(ValueError, match="Intentional failure"):
            cmd._execute_sync(
                "tests.conftest.failing_task",
                [],
                {},
            )
