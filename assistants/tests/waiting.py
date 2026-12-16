"""Observe one database session waiting for another's transaction (pg_blocking_pids)."""

import time

import pytest
from django.db import connection, connections


def on_database_connection(pid, operation):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SET lock_timeout = '12s'")
            cursor.execute("SELECT pg_backend_pid()")
            pid.set_result(cursor.fetchone()[0])
        return operation()
    finally:
        connections.close_all()


def waits_for_this_transaction(pid, work):
    """True once PostgreSQL shows `pid` waiting for this session; False if `work` finished."""
    deadline = time.monotonic() + 8
    with connection.cursor() as cursor:
        while time.monotonic() < deadline:
            cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [pid])
            if cursor.fetchone()[0]:
                return True
            if work.done():
                work.result()
                return False
            time.sleep(0.02)
    pytest.fail("Neither a completed database operation nor its expected lock wait was observed")
