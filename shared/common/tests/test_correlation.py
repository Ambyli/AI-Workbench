"""Tests for common.correlation.context: the request id ContextVar and the log filter that
stamps it on every record."""

import asyncio
import logging

from common.correlation import context
from common.correlation import RequestIDFilter, request_id_var


def _record() -> logging.LogRecord:
    return logging.LogRecord("t", logging.INFO, __file__, 1, "msg", None, None)


def test_outside_a_request_the_id_is_a_dash():
    assert context.request_id_var.get() == "-"
    record = _record()
    assert context.RequestIDFilter().filter(record) is True
    assert record.request_id == "-"


def test_the_filter_stamps_the_current_id_and_a_reset_restores_the_last():
    token = context.request_id_var.set("abc12345")
    try:
        record = _record()
        context.RequestIDFilter().filter(record)
        assert record.request_id == "abc12345"
    finally:
        context.request_id_var.reset(token)
    assert context.request_id_var.get() == "-"


def test_each_task_has_its_own_id():
    async def one(rid: str) -> str:
        context.request_id_var.set(rid)
        await asyncio.sleep(0)
        return context.request_id_var.get()

    async def both() -> list:
        return await asyncio.gather(one("a"), one("b"))

    assert asyncio.run(both()) == ["a", "b"]
    assert context.request_id_var.get() == "-"


def test_the_package_exports_the_same_objects():
    assert request_id_var is context.request_id_var
    assert RequestIDFilter is context.RequestIDFilter
