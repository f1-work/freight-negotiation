"""Smoke-тест: проект и пакеты собираются и импортируются."""

import app
import domain


def test_packages_importable() -> None:
    assert app.__name__ == "app"
    assert domain.__name__ == "domain"
