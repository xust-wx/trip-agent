from __future__ import annotations

from collections.abc import Iterator

import pytest

from trip_agent.core.config import get_settings


@pytest.fixture(autouse=True)
def _force_mock_modes_in_tests(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[None]:
    """默认对所有非 @pytest.mark.live 测试强制启用全 Mock 模式，防止误读 .env 产生真实 API 费用。"""
    if request.node.get_closest_marker("live") is None:
        monkeypatch.setenv("LLM_MODE", "mock")
        monkeypatch.setenv("AMAP_MODE", "mock")
        monkeypatch.setenv("WEATHER_MODE", "mock")
        monkeypatch.setenv("SEARCH_MODE", "mock")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
