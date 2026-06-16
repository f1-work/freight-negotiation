"""Жизненный цикл воркера: SIGTERM гасит задачи корректно, падение — fail-fast.

Без обработчика SIGTERM (docker stop, systemd) убивал бы процесс мгновенно:
посреди батча, без закрытия соединений в `finally` воркера.
"""

from __future__ import annotations

import asyncio
import os
import signal

import pytest

from app.platform.runtime import run_until_shutdown


async def test_sigterm_cancels_tasks_and_returns_cleanly() -> None:
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def worker_loop() -> None:
        started.set()
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    run = asyncio.create_task(run_until_shutdown(worker_loop()))
    async with asyncio.timeout(5):
        await started.wait()
        os.kill(os.getpid(), signal.SIGTERM)
        # Возврат без исключения — вызывающий main() дойдёт до своего finally.
        await run
        await cancelled.wait()


async def test_task_failure_propagates_and_cancels_siblings() -> None:
    sibling_cancelled = asyncio.Event()

    async def failing() -> None:
        raise RuntimeError("boom")

    async def sibling() -> None:
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            sibling_cancelled.set()
            raise

    # Fail-fast сохраняется: процесс выходит ненулевым кодом, рестарт — супервизор.
    with pytest.raises(ExceptionGroup):
        async with asyncio.timeout(5):
            await run_until_shutdown(failing(), sibling())
    assert sibling_cancelled.is_set()
