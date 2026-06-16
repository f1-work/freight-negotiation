"""Иерархия доменных исключений.

Все наследуются от `DomainError`, поэтому application-слой может ловить
доменные ошибки одним типом, не перечисляя конкретные.
"""


class DomainError(Exception):
    """Базовое доменное исключение."""


class InvalidMessageError(DomainError):
    """Сообщение не содержит достаточно данных для безопасной обработки."""


class DomainValidationError(DomainError):
    """Некорректный аргумент доменной команды или фабрики."""


class ThreadAlreadyAttachedError(DomainError):
    """Попытка привязать к офферу второй тред (инвариант 1:1)."""


class MessageNotFoundError(DomainError):
    """Сообщение с данным идентификатором не найдено в треде."""


class DuplicateMessageError(DomainError):
    """Сообщение с таким id или внешней ссылкой уже есть в треде."""


class DuplicateAnalysisError(DomainError):
    """Анализ для этого входящего сообщения уже есть в треде."""


class OurPriceRequiredError(DomainError):
    """Операция требует установленной `our_price`.

    Поднимается при снятии паузы без цены и при попытке опустошить уже
    установленную цену (ADR-0016).
    """
