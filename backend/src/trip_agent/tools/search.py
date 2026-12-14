from __future__ import annotations

import asyncio
import logging
import re
import time
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from pydantic import BaseModel, Field

from trip_agent.core.cache import SQLiteCache
from trip_agent.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

_TAG_ESCAPE_RE = re.compile(r"</?\s*external_search_data\b[^>]*>", re.IGNORECASE)
_GENERIC_QUERY_TOKENS = {
    "攻略",
    "推荐",
    "旅游",
    "预约",
    "美食",
    "餐厅",
    "景点",
    "避坑",
    "小红书",
    "抖音",
    "必去",
    "必吃",
    "探店",
    "室内",
    "下雨天",
    "热门",
    "打卡",
    "携程",
    "连锁",
    "连锁酒店",
    "评分",
    "排行榜",
    "高分",
    "酒店",
    "口碑",
    "高评分",
    "全季",
    "亚朵",
    "汉庭",
    "如家",
    "如家精选",
    "桔子水晶",
    "希尔顿欢朋",
    "智选假日",
    "维也纳国际",
    "锦江之星",
    "7天",
    "格林豪泰",
    "万豪",
    "希尔顿",
    "君悦",
    "洲际",
    "香格里拉",
    "凯悦",
}

HttpPostFn = Callable[[str, dict[str, str], dict[str, Any], float], Awaitable[dict[str, Any]]]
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


class SearchResponse(BaseModel):
    """搜索服务返回载荷，显式携带数据来源与降级标志。"""

    results: list[SearchResult] = Field(default_factory=list)
    provider: str
    degraded: bool = False
    degrade_reason: str = ""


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
        if (
            not isinstance(payload, dict)
            or payload.get("code") not in (None, 200)
            or payload.get("data") is None
        ):
            code = payload.get("code") if isinstance(payload, dict) else "invalid"
            raise RuntimeError(f"Bocha API error: code={code}")
        data_obj = payload.get("data")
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

        async with AsyncTavilyClient(api_key=self.api_key) as client:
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
    """免费 DuckDuckGo 兜底（国内无代理易不可达，带严格超时与进程内熔断冷却）。"""

    provider_name = "duckduckgo"

    def __init__(
        self,
        timeout_seconds: float = 8.0,
        cooldown_seconds: float = 90.0,
        search_fn: DdgSearchFn | None = None,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self.cooldown_seconds = cooldown_seconds
        self._search_fn = search_fn or self._run_ddgs
        self._circuit_open_until: float = 0.0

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
        now = time.monotonic()
        if now < self._circuit_open_until:
            raise RuntimeError("DDG circuit breaker open (cooling down)")
        try:
            return await asyncio.wait_for(
                self._search_fn(query, max_results),
                timeout=self.timeout_seconds,
            )
        except Exception:
            self._circuit_open_until = time.monotonic() + self.cooldown_seconds
            raise


_MOCK_GUIDES: list[dict[str, str]] = [
    {
        "city": "北京",
        "title": "北京故宫与国家博物馆预约与游览提示（离线示例）",
        "url": "https://www.dpm.org.cn/",
        "snippet": (
            "故宫博物院与国家博物馆均实行实名预约制，周一例行闭馆；"
            "建议携带身份证原件按预约时段从午门或东华门步行前往。"
        ),
    },
    {
        "city": "北京",
        "title": "北京烤鸭与铜锅涮肉口碑餐厅参考（离线示例）",
        "url": "https://www.visitbeijing.com.cn/",
        "snippet": "四季民福故宫店与南门涮肉天坛店常需排队，建议错峰或提前线上取号。",
    },
    {
        "city": "杭州",
        "title": "杭州西湖与灵隐寺出行预约提示（离线示例）",
        "url": "https://westlake.hangzhou.gov.cn/",
        "snippet": (
            "西湖景区周末实行机动车限行，建议地铁换乘或骑行；灵隐飞来峰建议早 8 点前抵达避开人流。"
        ),
    },
    {
        "city": "杭州",
        "title": "杭州杭帮菜口碑餐厅参考（离线示例）",
        "url": "https://wgly.hangzhou.gov.cn/",
        "snippet": "福缘居酒楼（河坊街）与新白鹿湖滨银泰店性价比高，靠近西湖景区。",
    },
    {
        "city": "成都",
        "title": "成都大熊猫基地预约与交通提示（离线示例）",
        "url": "https://www.panda.org.cn/",
        "snippet": "熊猫基地上午大熊猫活跃度更高，建议早间入园；春熙路地铁可直达多个核心商圈。",
    },
    {
        "city": "西安",
        "title": "西安陕西历史博物馆与兵马俑预约提示（离线示例）",
        "url": "https://www.sxhm.com/",
        "snippet": "陕历博实行预约购票且周一闭馆；大唐不夜城适合 19:00 后夜间游览。",
    },
    {
        "city": "厦门",
        "title": "厦门鼓浪屿船票官方购票避坑提示（离线示例）",
        "url": "https://www.xmferry.com/",
        "snippet": "前往鼓浪屿请通过官方码头购票乘船，勿轻信黄牛高价套票。",
    },
    {
        "city": "上海",
        "title": "上海外滩、上博东馆预约与闭馆提示（离线示例）",
        "url": "https://www.shanghaimuseum.net/",
        "snippet": (
            "外滩景观灯通常晚间开启至 22:00；"
            "上海博物馆东馆每周二闭馆（人民广场馆每周一闭馆，国定节假日除外）。"
        ),
    },
    {
        "city": "杭州",
        "title": "杭州携程高评分连锁酒店口碑榜（离线示例）",
        "url": "https://hotels.ctrip.com/hotels/list?city=17",
        "snippet": (
            "携程用户高赞连锁推荐：杭州君悦酒店(湖滨银泰店) 携程4.8分、"
            "全季酒店(杭州西湖湖滨银泰店) 携程4.8分、亚朵酒店近西湖商圈出行便利。"
        ),
    },
    {
        "city": "北京",
        "title": "北京携程高评分连锁酒店推荐榜（离线示例）",
        "url": "https://hotels.ctrip.com/hotels/list?city=1",
        "snippet": (
            "携程热搜口碑连锁酒店：全季酒店(北京天安门前门店) 携程4.8分、"
            "北京王府井希尔顿酒店 携程4.8分、汉庭优佳酒店(北京东四地铁站店) 携程4.6分。"
        ),
    },
    {
        "city": "成都",
        "title": "成都携程热门连锁酒店推荐（离线示例）",
        "url": "https://hotels.ctrip.com/hotels/list?city=28",
        "snippet": (
            "携程高评分连锁：亚朵酒店(成都春熙路太古里店) 携程4.8分、全季酒店(春熙路店) 携程4.7分。"
        ),
    },
]


class MockSearchProvider(SearchProvider):
    """离线高保真攻略与口碑检索兜底源（仅在显式 mock 模式下使用）。"""

    provider_name = "mock"

    async def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        q = query.strip()
        city_hits = [item for item in _MOCK_GUIDES if item["city"] in q]
        query_terms = [tok for tok in q.split() if tok]
        if city_hits:
            matched = sorted(
                city_hits,
                key=lambda item: sum(
                    1
                    for tok in query_terms
                    if tok != item["city"] and tok in (item["title"] + item["snippet"])
                ),
                reverse=True,
            )
        else:
            specific_tokens = [tok for tok in query_terms if tok not in _GENERIC_QUERY_TOKENS]
            matched = [
                item
                for item in _MOCK_GUIDES
                if any(tok in item["title"] + item["snippet"] for tok in specific_tokens)
            ]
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
    """多源联网搜索门面：auto 模式构建 Bocha->Tavily->DuckDuckGo 降级链，失败不伪造来源。"""

    CACHE_TTL_SECONDS = 21600

    def __init__(
        self,
        settings: Settings | None = None,
        provider: SearchProvider | None = None,
        cache: SQLiteCache | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        if provider is not None:
            self._providers: list[SearchProvider] = [provider]
        elif self.settings.search_mode == "auto":
            chain: list[SearchProvider] = []
            if self.settings.bocha_api_key.strip() not in ("", "your_api_key_here"):
                chain.append(BochaSearchProvider(api_key=self.settings.bocha_api_key))
            if self.settings.tavily_api_key.strip() not in ("", "your_api_key_here"):
                chain.append(TavilySearchProvider(api_key=self.settings.tavily_api_key))
            chain.append(
                DuckDuckGoSearchProvider(timeout_seconds=self.settings.search_ddg_timeout_seconds)
            )
            self._providers = chain
        else:
            mode = self.settings.effective_search_mode
            if mode == "bocha":
                self._providers = [BochaSearchProvider(api_key=self.settings.bocha_api_key)]
            elif mode == "tavily":
                self._providers = [TavilySearchProvider(api_key=self.settings.tavily_api_key)]
            elif mode == "duckduckgo":
                self._providers = [
                    DuckDuckGoSearchProvider(
                        timeout_seconds=self.settings.search_ddg_timeout_seconds
                    )
                ]
            else:
                self._providers = [MockSearchProvider()]

        self.provider: SearchProvider = self._providers[0]
        self.cache = cache or SQLiteCache(
            db_path=self.settings.resolved_cache_db_path,
            default_ttl=self.CACHE_TTL_SECONDS,
        )

    async def search(self, query: str, max_results: int = 5) -> SearchResponse:
        clean_query = query.strip()
        last_reason = ""
        last_provider = self.provider.provider_name

        for idx, current in enumerate(self._providers):
            p_name = current.provider_name
            last_provider = p_name
            payload = {
                "provider": p_name,
                "query": clean_query,
                "max_results": max_results,
            }
            cached = await self.cache.get("web_search", payload)
            if cached:
                return SearchResponse(
                    results=[SearchResult.model_validate(item) for item in cached],
                    provider=p_name,
                    degraded=idx > 0,
                    degrade_reason=last_reason if idx > 0 else "",
                )

            try:
                hits = await current.search(query=clean_query, max_results=max_results)
                if hits:
                    await self.cache.set(
                        "web_search",
                        payload,
                        [h.model_dump() for h in hits],
                        ttl=self.CACHE_TTL_SECONDS,
                    )
                return SearchResponse(
                    results=hits,
                    provider=p_name,
                    degraded=idx > 0,
                    degrade_reason=last_reason if idx > 0 else "",
                )
            except Exception as exc:  # noqa: BLE001
                last_reason = str(exc)
                logger.warning("Search provider %s failed for query '%s': %s", p_name, query, exc)

        return SearchResponse(
            results=[],
            provider=last_provider,
            degraded=True,
            degrade_reason=last_reason,
        )
