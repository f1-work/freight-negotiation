"""Порты домена — интерфейсы инфраструктуры с инвертированной зависимостью.

Домен объявляет, что ему нужно от внешнего мира (хранение агрегатов,
LLM-анализ); реализации живут в `app` и подставляются снаружи. Сам домен
ничего инфраструктурного не импортирует.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date

from .aggregates import OfferContext, Thread
from .entities import NegotiationAnalysis
from .value_objects import ExternalMessageRef, ThreadId


class ThreadRepository(ABC):
    """Порт хранения агрегата `Thread`."""

    @abstractmethod
    async def exists_by_external_ref(self, ref: ExternalMessageRef) -> bool:
        """True, если какой-то тред уже содержит сообщение с данной внешней ссылкой.

        Дешёвая проверка дубликата: домену нужен только факт — загрузка
        всего агрегата ради него была бы лишним I/O.
        """

    @abstractmethod
    async def find_by_external_thread_id(self, external_thread_id: str) -> Thread | None:
        """Ищет `Thread` по внешнему идентификатору переписки."""

    @abstractmethod
    async def get(self, thread_id: ThreadId) -> Thread | None:
        """Загружает `Thread` по идентификатору; не найден — None."""

    @abstractmethod
    async def save(self, thread: Thread) -> None:
        """Сохраняет новый или обновлённый `Thread`."""


class NegotiationAnalyzer(ABC):
    """Порт анализа переписки внешней LLM.

    Реализация — ACL-адаптер инфраструктуры; какая именно модель и SDK за
    ним стоят, домен не знает. На вход — весь контекст переговора, на
    выход — построенный `NegotiationAnalysis`.
    """

    @abstractmethod
    async def analyze(
        self,
        thread: Thread,
        offer: OfferContext,
        current_date: date,
    ) -> NegotiationAnalysis:
        """Анализирует переписку треда вместе с данными оффера и текущей датой.

        `message_id` результата привязывается к последнему входящему
        сообщению треда. Сетевой I/O (вызов LLM) выполняет реализация —
        в домене остаётся только контракт.
        """
