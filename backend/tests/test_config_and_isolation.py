from __future__ import annotations

from trip_agent.core import Settings, get_settings


def test_pytest_isolation_forces_all_mock_modes_even_after_cache() -> None:
    s = get_settings()
    assert s.effective_llm_mode == "mock"
    assert s.effective_amap_mode == "mock"
    assert s.effective_weather_mode == "mock"
    assert s.effective_search_mode == "mock"


def test_effective_modes_auto_resolution() -> None:
    s_bocha = Settings(
        llm_api_key="sk-real",
        llm_mode="auto",
        bocha_api_key="bocha-key",
        tavily_api_key="tvly-key",
        search_mode="auto",
        weather_mode="auto",
    )
    assert s_bocha.effective_llm_mode == "live"
    assert s_bocha.effective_search_mode == "bocha"
    assert s_bocha.effective_weather_mode == "open_meteo"

    s_tavily = Settings(bocha_api_key="", tavily_api_key="tvly-key", search_mode="auto")
    assert s_tavily.effective_search_mode == "tavily"

    s_ddg = Settings(bocha_api_key="", tavily_api_key="", search_mode="auto")
    assert s_ddg.effective_search_mode == "duckduckgo"

    s_placeholder = Settings(llm_api_key="your_deepseek_api_key_here", llm_mode="auto")
    assert s_placeholder.effective_llm_mode == "mock"
