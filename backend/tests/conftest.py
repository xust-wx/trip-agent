from __future__ import annotations

from collections.abc import Iterator

import pytest

from trip_agent.core.config import get_settings


@pytest.fixture(autouse=True)
def _force_mock_modes_in_tests(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[None]:
    """默认对所有非 @pytest.mark.live 测试强制启用全 Mock 模式并屏蔽真实 API Key，杜绝误扣费。"""
    if request.node.get_closest_marker("live") is None:
        monkeypatch.setenv("LLM_MODE", "mock")
        monkeypatch.setenv("AMAP_MODE", "mock")
        monkeypatch.setenv("WEATHER_MODE", "mock")
        monkeypatch.setenv("SEARCH_MODE", "mock")
        monkeypatch.setenv("LLM_API_KEY", "")
        monkeypatch.setenv("AMAP_API_KEY", "")
        monkeypatch.setenv("BOCHA_API_KEY", "")
        monkeypatch.setenv("TAVILY_API_KEY", "")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
