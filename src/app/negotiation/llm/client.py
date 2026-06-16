"""Тонкая обёртка над OpenAI SDK — единственная точка сетевого I/O к LLM.

Держим адаптер (`analyzer.py`) свободным от деталей SDK: он работает с
`OpenAIClient.complete_json(system, user) -> str`. Ключ/модель/таймаут — из
`Settings`, не хардкод.
"""

from __future__ import annotations

from openai import AsyncOpenAI

from app.platform.config import Settings


class OpenAIClient:
    def __init__(self, *, api_key: str, model: str, timeout: float) -> None:
        self._client = AsyncOpenAI(api_key=api_key, timeout=timeout)
        self._model = model

    @classmethod
    def from_settings(cls, settings: Settings) -> OpenAIClient:
        return cls(
            api_key=settings.openai_api_key,
            model=settings.openai_model,
            timeout=settings.openai_timeout,
        )

    async def complete_json(self, system: str, user: str) -> str:
        """Один вызов chat-completions со строгим JSON на выходе.

        Возвращает сырой JSON-текст ответа модели (парсит вызывающая сторона).
        """
        response = await self._client.chat.completions.create(
            model=self._model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            response_format={"type": "json_object"},
            temperature=0,
        )
        return response.choices[0].message.content or ""

    async def aclose(self) -> None:
        await self._client.close()
