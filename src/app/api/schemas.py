"""Граничные Pydantic-схемы HTTP API фильтров TimoCom.

Тонкая валидация входа `PUT /api/filters/` — по форме редактора фильтра, а НЕ по
полному API TimoCom (его сверяет поллер). Имена полей сохраняются в wire-формате
TimoCom (`startLocation`, `lengthRange_m`, `inclusiveMinimum`,
`vehicleProperties.body`) → ноль трансляции при последующей отправке в TimoCom.

Это НЕ доменные модели. `BodyEnum` — локальный для интеграции набор кузовов,
сознательно НЕ переиспользует доменный `VehicleBody` (фильтр — это критерий
запроса, оффер — факт; совпадение значений случайно).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class BodyEnum(StrEnum):
    """Типы кузова из редактора (ровно три кнопки)."""

    CURTAIN_SIDER = "CURTAIN_SIDER"
    MEGA = "MEGA"
    TAUTLINER = "TAUTLINER"


class PostalCodeArea(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # ISO-2 код страны: корректная форма и одновременно защита на границе —
    # значение подставляется редактором в `src`/`alt` флага, поэтому payload
    # с кавычками/тегами не должен попасть в хранилище (stored XSS).
    country: Annotated[str, Field(pattern=r"^[A-Z]{2}$")]
    # Алфавитно-цифровые токены — как санитайзер ввода в самом редакторе; та же
    # защита для значения чипа при рендере сохранённого фильтра.
    postalCodes: list[Annotated[str, Field(pattern=r"^[0-9A-Za-z]*$")]] = Field(
        default_factory=list
    )


class Location(BaseModel):
    model_config = ConfigDict(extra="forbid")

    objectType: Literal["postalCodeAreasArray"]
    postalCodeAreas: list[PostalCodeArea]


class IntRange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    inclusiveMinimum: int
    inclusiveMaximum: int

    @model_validator(mode="after")
    def _min_le_max(self) -> Self:
        if self.inclusiveMinimum > self.inclusiveMaximum:
            raise ValueError("inclusiveMinimum must be <= inclusiveMaximum")
        return self


class VehicleProperties(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: list[BodyEnum] = Field(default_factory=list)


class TimocomSearchFilter(BaseModel):
    """Поисковый запрос к бирже TimoCom в wire-формате.

    `extra="forbid"`: контракт на этой стадии — закрытый набор полей редактора;
    неизвестные ключи → 422. Реальный (более широкий) набор TimoCom сверяется на
    стадии поллера.
    """

    model_config = ConfigDict(extra="forbid")

    startLocation: Location
    destinationLocation: Location
    lengthRange_m: IntRange
    weightRange_t: IntRange
    vehicleProperties: VehicleProperties


# Дефолт отдаётся `GET /api/filters/` при пустом хранилище. Редактор показывает
# рабочий пример «от чего оттолкнуться».
DEFAULT_FILTERS: dict[str, Any] = {
    "startLocation": {
        "objectType": "postalCodeAreasArray",
        "postalCodeAreas": [{"country": "DE", "postalCodes": []}],
    },
    "destinationLocation": {
        "objectType": "postalCodeAreasArray",
        "postalCodeAreas": [{"country": "IT", "postalCodes": []}],
    },
    "lengthRange_m": {"inclusiveMinimum": 1, "inclusiveMaximum": 100},
    "weightRange_t": {"inclusiveMinimum": 1, "inclusiveMaximum": 100},
    "vehicleProperties": {"body": ["CURTAIN_SIDER", "MEGA", "TAUTLINER"]},
}
