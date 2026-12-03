from __future__ import annotations

import asyncio
import logging
import re
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from pydantic import BaseModel

from trip_agent.core.cache import SQLiteCache
from trip_agent.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

_TAG_ESCAPE_RE = re.compile(r"</?\s*external_search_data\b[^>]*>", re.IGNORECASE)

HttpPostFn = Callable[
    [str, dict[str, str], dict[str, Any], float], Awaitable[dict[str, Any]]
]
DdgSearchFn = Callable[[str, int], Awaitable[list["SearchResult"]]]


async def _default_http_post(
    url: str,
    headers: dict[str, str],
    json_body: dict[str, Any],
    timeout: float,
) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(url, headers=headers, json=json_body)
        resp.raise_for_status()
        return resp.json()


class SearchResult(BaseModel):
    """标准化的外部联网搜索结果条目。"""

    title: str
    url: str
    snippet: str
    source_provider: str


def _sanitize_text(text: str) -> str:
    return _TAG_ESCAPE_RE.sub("[escaped_tag]", text or "").strip()


def format_search_results_for_prompt(results: list[SearchResult]) -> str:
    """将不可信外部搜索摘要装入隔离数据区并转义闭合标签，防止 Prompt Injection。"""
    lines: list[str] = ["<external_search_data>"]
    for idx, item in enumerate(results, start=1):
        safe_title = _sanitize_text(item.title)
        safe_snippet = _sanitize_text(item.snippet)
        safe_url = _sanitize_text(item.url)
        lines.append(f"[{idx}] 标题: {safe_title} | 来源: {safe_url}")
        lines.append(f"    摘要: {safe_snippet}")
    lines.append("</external_search_data>")
    return "\n".join(lines)


class SearchProvider(ABC):
    provider_name: str = "base"

    @abstractmethod
    async def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        """按关键词执行联网搜索。"""


class BochaSearchProvider(SearchProvider):
    """对接国内直连稳定的博查 Web Search API。"""

    provider_name = "bocha"
    ENDPOINT = "https://api.bochaai.com/v1/web-search"

    def __init__(
        self,
        api_key: str,
        timeout_seconds: float = 8.0,
        http_post: HttpPostFn | None = None,
    ) -> None:
        self.api_key = api_key.strip()
        self.timeout_seconds = timeout_seconds
        self._http_post = http_post or _default_http_post

    async def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        if not self.api_key:
            raise ValueError("BOCHA_API_KEY is required for BochaSearchProvider")
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        body: dict[str, Any] = {
            "query": query,
            "count": max(1, min(10, int(max_results))),
            "summary": True,
        }
        payload = await self._http_post(self.ENDPOINT, headers, body, self.timeout_seconds)
        data_obj = payload.get("data") if isinstance(payload, dict) else None
        web_pages = data_obj.get("webPages") if isinstance(data_obj, dict) else None
        items = (web_pages.get("value") if isinstance(web_pages, dict) else None) or []
        results: list[SearchResult] = []
        for raw in items[:max_results]:
            url = str(raw.get("url") or "").strip()
            if not url:
                continue
            results.append(
                SearchResult(
                    title=str(raw.get("name") or raw.get("title") or query),
                    url=url,
                    snippet=str(raw.get("summary") or raw.get("snippet") or ""),
                    source_provider=self.provider_name,
                )
            )
        return results


class TavilySearchProvider(SearchProvider):
    """对接 Tavily Search API。"""

    provider_name = "tavily"

    def __init__(self, api_key: str, timeout_seconds: float = 8.0) -> None:
        self.api_key = api_key.strip()
        self.timeout_seconds = timeout_seconds

    async def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        if not self.api_key:
            raise ValueError("TAVILY_API_KEY is required for TavilySearchProvider")
        from tavily import AsyncTavilyClient

        client = AsyncTavilyClient(api_key=self.api_key)
        resp = await asyncio.wait_for(
            client.search(query=query, max_results=max_results),
            timeout=self.timeout_seconds,
        )
        items = resp.get("results") or []
        return [
            SearchResult(
                title=str(item.get("title") or query),
                url=str(item.get("url") or ""),
                snippet=str(item.get("content") or ""),
                source_provider=self.provider_name,
            )
            for item in items[:max_results]
            if item.get("url")
        ]


class DuckDuckGoSearchProvider(SearchProvider):
    """免费 DuckDuckGo 兜底（国内无代理易不可达，强制 3 秒严格超时熔断）。"""

    provider_name = "duckduckgo"

    def __init__(
        self,
        timeout_seconds: float = 3.0,
        search_fn: DdgSearchFn | None = None,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self._search_fn = search_fn or self._run_ddgs

    async def _run_ddgs(self, query: str, max_results: int) -> list[SearchResult]:
        from ddgs import DDGS

        ddg_timeout = max(1, int(self.timeout_seconds))

        def _sync_call() -> list[dict[str, Any]]:
            with DDGS(timeout=ddg_timeout) as ddgs:
                return list(ddgs.text(query, max_results=max_results))

        raw_items = await asyncio.to_thread(_sync_call)
        return [
            SearchResult(
                title=str(item.get("title") or query),
                url=str(item.get("href") or item.get("url") or ""),
                snippet=str(item.get("body") or item.get("snippet") or ""),
                source_provider=self.provider_name,
            )
            for item in raw_items[:max_results]
            if item.get("href") or item.get("url")
        ]

    async def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        return await asyncio.wait_for(
            self._search_fn(query, max_results),
            timeout=self.timeout_seconds,
        )


_MOCK_GUIDES: list[dict[str, str]] = [
    {
        "city": "北京",
        "title": "北京故宫与国家博物馆最新预约与避坑指南",
        "url": "https://www.dpm.org.cn/Visit.html",
        "snippet": "故宫博物院与国家博物馆均实行实名预约制，提前7天放票，周一例行闭馆；建议携带身份证从东华门绕行午门安检更快。",
    },
    {
        "city": "北京",
        "title": "北京地道烤鸭与铜锅涮肉口碑清单",
        "url": "https://travel.example.com/beijing-food-guide",
        "snippet": "四季民福故宫店景观佳但需提前线上取号；南门涮肉天坛店适合游览天坛后就餐。",
    },
    {
        "city": "杭州",
        "title": "杭州西湖、灵隐寺出行与预约避坑攻略",
        "url": "https://westlake.hangzhou.gov.cn/guide",
        "snippet": "西湖景区周末实行机动车单双号限行，强烈建议地铁+共享单车/步行；灵隐飞来峰建议早8点前抵达避开旅行团。",
    },
    {
        "city": "杭州",
        "title": "杭州杭帮菜本地人口碑餐厅推荐",
        "url": "https://travel.example.com/hangzhou-dining",
        "snippet": "福缘居酒楼（脆皮大肠）、新白鹿及湖滨银泰片区餐厅性价比高，西湖醋鱼建议谨慎点单。",
    },
    {
        "city": "成都",
        "title": "成都大熊猫基地与三星堆预约交通提示",
        "url": "https://www.panda.org.cn/visit",
        "snippet": "熊猫基地上午花花等大熊猫活跃度最高，建议7:30入园；春熙路/太古里周边地铁直达各核心景点。",
    },
    {
        "city": "西安",
        "title": "西安陕西历史博物馆与兵马俑预约攻略",
        "url": "https://www.sxhm.com/guide",
        "snippet": "陕历博门票极紧俏需提前预约（周一闭馆）；大唐不夜城适合晚间19:00后游览。",
    },
    {
        "city": "厦门",
        "title": "厦门鼓浪屿船票官方购买避坑提示",
        "url": "https://xmferry.com/notice",
        "snippet": "游客前往鼓浪屿须从邮轮中心厦鼓码头或第一码头乘船，切勿轻信黄牛高价套票；八市海鲜注意明码标价。",
    },
    {
        "city": "上海",
        "title": "上海外滩、上博东馆预约与夜景观赏时间",
        "url": "https://www.shanghaimuseum.net/visit",
        "snippet": "外滩万国建筑群景观灯通常18:00/19:00开启至22:00；上海博物馆周二闭馆需注意区分。",
    },
]


class MockSearchProvider(SearchProvider):
    """离线高保真攻略与口碑检索兜底源。"""

    provider_name = "mock"

    async def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        q = query.strip()
        city_hits = [item for item in _MOCK_GUIDES if item["city"] in q]
        token_hits = [
            item
            for item in _MOCK_GUIDES
            if item not in city_hits
            and any(tok in item["title"] + item["snippet"] for tok in q.split())
        ]
        matched = (city_hits + token_hits) or _MOCK_GUIDES[:max_results]
        return [
            SearchResult(
                title=item["title"],
                url=item["url"],
                snippet=item["snippet"],
                source_provider=self.provider_name,
            )
            for item in matched[:max_results]
        ]


class SearchService:
    """多源联网搜索门面：支持博查/Tavily/DDG(3s熔断)/Mock 自动降级与 6 小时 SQLite 缓存。"""

    CACHE_TTL_SECONDS = 21600

    def __init__(
        self,
        settings: Settings | None = None,
        provider: SearchProvider | None = None,
        cache: SQLiteCache | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        if provider is not None:
            self.provider = provider
        else:
            mode = self.settings.effective_search_mode
            if mode == "bocha":
                self.provider = BochaSearchProvider(api_key=self.settings.bocha_api_key)
            elif mode == "tavily":
                self.provider = TavilySearchProvider(api_key=self.settings.tavily_api_key)
            elif mode == "duckduckgo":
                self.provider = DuckDuckGoSearchProvider(
                    timeout_seconds=self.settings.search_ddg_timeout_seconds
                )
            else:
                self.provider = MockSearchProvider()

        self._fallback = MockSearchProvider()
        self.last_used_provider: str = self.provider.provider_name
        self.cache = cache or SQLiteCache(
            db_path=self.settings.resolved_cache_db_path,
            default_ttl=self.CACHE_TTL_SECONDS,
        )

    async def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        payload = {
            "provider": self.provider.provider_name,
            "query": query.strip(),
            "max_results": max_results,
        }
        cached = await self.cache.get("web_search", payload)
        if cached is not None:
            self.last_used_provider = self.provider.provider_name
            return [SearchResult.model_validate(item) for item in cached]

        try:
            hits = await self.provider.search(query=query, max_results=max_results)
            if not hits and self.provider.provider_name != "mock":
                raise RuntimeError("Empty search response from upstream provider")
            self.last_used_provider = self.provider.provider_name
            await self.cache.set(
                "web_search",
                payload,
                [h.model_dump() for h in hits],
                ttl=self.CACHE_TTL_SECONDS,
            )
            return hits
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Search provider %s failed for query '%s', circuit-breaking to mock: %s",
                self.provider.provider_name,
                query,
                exc,
            )
            self.last_used_provider = self._fallback.provider_name
            return await self._fallback.search(query=query, max_results=max_results)
