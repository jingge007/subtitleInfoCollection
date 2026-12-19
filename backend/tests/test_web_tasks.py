from __future__ import annotations

import asyncio
import concurrent.futures
import sys
from types import SimpleNamespace

import pytest

import subtitle_info_collection.web.tasks as tasks_module
from subtitle_info_collection.web.tasks import TaskContext, TaskRuntime


def test_update_stats_accepts_keyword_values():
    context = TaskContext("test")

    context.update_stats(totalCount=12, skippedCount=2)

    assert context.snapshot()["stats"] == {"totalCount": 12, "skippedCount": 2}


def test_progress_snapshot_never_reports_total_below_current():
    context = TaskContext("test")

    context.set_progress(272, 250, "第 6 页")
    snapshot = context.snapshot()

    assert snapshot["current"] == 272
    assert snapshot["total"] == 272


def test_snapshot_returns_oldest_pending_logs_and_keeps_cursor_contiguous():
    context = TaskContext("test")
    for index in range(5):
        context.append_log(f"第 {index + 1} 条")

    first = context.snapshot(log_cursor=0, log_limit=2)
    second = context.snapshot(log_cursor=first["nextLogCursor"], log_limit=2)
    third = context.snapshot(log_cursor=second["nextLogCursor"], log_limit=2)

    assert first["logs"] == ["第 1 条", "第 2 条"]
    assert second["logs"] == ["第 3 条", "第 4 条"]
    assert third["logs"] == ["第 5 条"]


def test_snapshot_resets_stale_cursor_from_previous_task():
    context = TaskContext("test")
    context.reset()
    for index in range(10):
        context.append_log(f"新任务 {index + 1}")

    snapshot = context.snapshot(log_cursor=350)

    assert len(snapshot["logs"]) == 10
    assert snapshot["nextLogCursor"] == 10


async def _wait_for(predicate, timeout: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("等待条件超时")


def _verification_request():
    return SimpleNamespace(
        provider="subhd",
        provider_subtitle_id="12345",
        subtitle_title="示例字幕",
        detail_url="https://example.com/1",
        verification_html="",
        verification_image_data_uri="",
        suggested_code="",
        suggested_confidence=0.0,
        ocr_message="",
    )


@pytest.mark.asyncio
async def test_verification_id_increments_and_resets():
    context = TaskContext("test")
    first = asyncio.create_task(context.request_verification(_verification_request()))
    await _wait_for(lambda: context.snapshot()["verification"] is not None)
    assert context.snapshot()["verification"]["verificationId"] == 1

    context.submit_verification("1234")
    result = await first
    assert result.code == "1234"
    assert context.snapshot()["verification"] is None

    second = asyncio.create_task(context.request_verification(_verification_request()))
    await _wait_for(lambda: context.snapshot()["verification"] is not None)
    assert context.snapshot()["verification"]["verificationId"] == 2
    context.refresh_verification()
    assert (await second).refresh is True

    context.reset()
    assert context.snapshot()["verification"] is None
    third = asyncio.create_task(context.request_verification(_verification_request()))
    await _wait_for(lambda: context.snapshot()["verification"] is not None)
    assert context.snapshot()["verification"]["verificationId"] == 1
    context.submit_verification("")
    await third


@pytest.mark.asyncio
async def test_request_verification_plays_sound_when_enabled(monkeypatch):
    calls: list[int] = []

    class FakeWinsound:
        MB_ICONASTERISK = 64

        @staticmethod
        def MessageBeep(kind: int) -> None:
            calls.append(kind)

    monkeypatch.setitem(sys.modules, "winsound", FakeWinsound)
    monkeypatch.setattr(tasks_module.sys, "platform", "win32")
    context = TaskContext("test")
    context.captcha_sound_enabled = True

    task = asyncio.create_task(context.request_verification(_verification_request()))
    await _wait_for(lambda: context.snapshot()["verification"] is not None)
    context.submit_verification("1")
    await task

    assert calls == [FakeWinsound.MB_ICONASTERISK]


@pytest.mark.asyncio
async def test_cancelled_verification_wait_clears_payload():
    context = TaskContext("test")
    task = asyncio.create_task(context.request_verification(_verification_request()))
    await _wait_for(lambda: context.snapshot()["verification"] is not None)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert context.snapshot()["verification"] is None


def test_current_future_is_thread_safe_accessor():
    context = TaskContext("test")
    future = concurrent.futures.Future()

    context.set_future(future)

    assert context.current_future is future


def test_task_done_records_exception_for_current_future():
    runtime = TaskRuntime()
    context = TaskContext("test")
    future = concurrent.futures.Future()
    context.set_future(future)
    future.set_exception(RuntimeError("后台失败"))

    runtime._on_task_done(context, future)

    assert context.status == "error"
    assert "后台失败" in context.error


def test_task_done_ignores_future_from_previous_task():
    runtime = TaskRuntime()
    context = TaskContext("test")
    context.set_future(concurrent.futures.Future())
    stale = concurrent.futures.Future()
    stale.set_exception(RuntimeError("旧任务失败"))

    runtime._on_task_done(context, stale)

    assert context.status != "error"


def test_cancelled_future_marks_aborting_task_as_aborted():
    runtime = TaskRuntime()
    context = TaskContext("test")
    future = concurrent.futures.Future()
    context.set_future(future)
    context.set_status("aborting")
    future.cancel()

    runtime._on_task_done(context, future)

    assert context.status == "aborted"
