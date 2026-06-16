"""Жизненный цикл воркер-процесса: TaskGroup + корректное гашение по сигналу.

SIGTERM (docker stop, systemd) и SIGINT (Ctrl+C) отменяют задачи группы;
`run_until_shutdown` возвращается без исключения, и `main()` воркера доходит до
своего `finally` (закрытие Redis/engine/клиентов). Без обработчика SIGTERM убивал
бы процесс мгновенно — посреди батча, не закрывая соединений.

Fail-fast сохраняется: упавшая задача отменяет остальных, ExceptionGroup
пробрасывается, процесс выходит ненулевым кодом — рестарт делает супервизор
(`restart: unless-stopped` в docker-compose).
"""

from __future__ import annotations

import asyncio
import signal
from collections.abc import Coroutine
from typing import Any

import structlog

_SIGNALS = (signal.SIGTERM, signal.SIGINT)


async def run_until_shutdown(*coros: Coroutine[Any, Any, None]) -> None:
    """Запускает задачи и работает до сигнала остановки или падения одной из них."""
    log = structlog.get_logger(__name__)
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()

    def _on_signal(sig: signal.Signals) -> None:
        log.info("worker.shutdown_signal", signal=sig.name)
        stop.set()

    for sig in _SIGNALS:
        loop.add_signal_handler(sig, _on_signal, sig)
    try:
        async with asyncio.TaskGroup() as tg:
            tasks = [tg.create_task(coro) for coro in coros]
            # При падении задачи TaskGroup сам отменит этот await и поднимет
            # ExceptionGroup; ждать сигнала дальше не нужно.
            await stop.wait()
            for task in tasks:
                task.cancel()
    finally:
        for sig in _SIGNALS:
            loop.remove_signal_handler(sig)
