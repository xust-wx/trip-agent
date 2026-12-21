from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[3]

_PLACEHOLDER_KEYS = {"", "your_deepseek_api_key_here", "your_api_key_here"}


def _has_real_key(val: str) -> bool:
    return val.strip() not in _PLACEHOLDER_KEYS


class Settings(BaseSettings):
    """全局应用配置，支持 .env 与环境变量覆盖。"""

    model_config = SettingsConfigDict(
        env_file=str(BACKEND_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # LLM 配置 (OpenAI 兼容协议，默认适配 DeepSeek)
    llm_api_key: str = Field(default="", description="DeepSeek / OpenAI 兼容 API Key")
    llm_base_url: str = Field(
        default="https://api.deepseek.com/v1",
        description="OpenAI 兼容接口 Base URL",
    )
    llm_model: str = Field(default="deepseek-chat", description="默认对话/规划模型名")
    llm_fast_model: str = Field(
        default="",
        description="可选：结构化候选提取与别名改写专用的快速低价模型名（留空复用 llm_model）",
    )
    llm_fast_base_url: str = Field(
        default="",
        description="可选：快模型 Base URL（留空复用 llm_base_url）",
    )
    llm_fast_api_key: str = Field(
        default="",
        description="可选：快模型 API Key（留空复用 llm_api_key）",
    )
    llm_temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    llm_timeout_seconds: float = Field(default=60.0, gt=0)
    llm_mode: Literal["auto", "live", "mock"] = Field(
        default="auto",
        description="auto=有有效Key走真实LLM否则Mock; live=强制真实LLM; mock=强制离线Mock",
    )
    enable_hitl1_prefetch: bool = Field(
        default=True,
        description="是否在 HITL #1 等待用户确认期间后台预取首选城市候选池",
    )
    enable_cache_warmup: bool = Field(
        default=False,
        description="是否在服务端启动时后台预热热门城市地图与推荐缓存",
    )

    # 高德地图 MCP 配置
    amap_api_key: str = Field(default="", description="高德开放平台 Web 服务 Key")
    amap_js_key: str = Field(
        default="",
        description="可选：前端高德 JS SDK Key（运行时通过 /api/v1/health 下发给前端地图）",
    )
    amap_security_js_code: str = Field(
        default="",
        description="可选：前端高德 JS 安全密钥（配合 amap_js_key 使用）",
    )
    amap_mcp_url: str = Field(
        default="https://mcp.amap.com/mcp",
        description="高德官方 Streamable HTTP MCP Endpoint",
    )
    amap_mode: Literal["auto", "mcp", "mock"] = Field(
        default="auto",
        description="auto=有Key走高德MCP否则Mock; mcp=强制MCP; mock=强制离线Mock",
    )
    amap_max_concurrency: int = Field(
        default=5,
        ge=1,
        le=20,
        description="高德 MCP 并发调用上限，用于避免触发 QPS 限流",
    )

    # 多日气象配置
    weather_mode: Literal["auto", "open_meteo", "amap", "mock"] = Field(
        default="auto",
        description="auto/open_meteo=默认免费Open-Meteo 16天预报; amap=高德天气; mock=离线Mock",
    )

    # 联网搜索配置
    search_mode: Literal["auto", "bocha", "tavily", "duckduckgo", "mock"] = Field(
        default="auto",
        description="auto=按 bocha->tavily->duckduckgo 顺序选择，异常自动熔断降级至 mock",
    )
    bocha_api_key: str = Field(default="", description="博查 Web Search API Key（国内直连优先）")
    tavily_api_key: str = Field(default="", description="Tavily Search API Key")
    search_ddg_timeout_seconds: float = Field(default=8.0, gt=0.0, le=20.0)

    # 存储与缓存配置
    cache_db_path: str = Field(default="./data/cache.db")
    app_db_path: str = Field(default="./data/app.db")
    checkpoint_db_path: str = Field(default="./data/checkpoints.db")
    cache_ttl_seconds: int = Field(default=86400, ge=0)

    # 服务配置
    app_host: str = Field(default="127.0.0.1")
    app_port: int = Field(default=8000)
    log_level: str = Field(default="INFO")
    enable_api_docs: bool = Field(
        default=False,
        description="是否开启 /docs、/redoc 与 /openapi.json（生产环境默认关闭）",
    )
    sse_heartbeat_seconds: float = Field(default=15.0, gt=0.0, le=120.0)
    run_event_retention_seconds: int = Field(default=86400, ge=60)
    run_event_cleanup_interval_seconds: float = Field(default=3600.0, gt=0.0)
    rate_limit_enabled: bool = Field(
        default=True,
        description="是否启用按 IP / X-User-Id 的滑窗速率限制",
    )
    rate_limit_rpm: int = Field(
        default=60,
        ge=1,
        le=6000,
        description="每个客户端每分钟允许的最大 API 请求数",
    )
    trust_proxy_headers: bool = Field(
        default=True,
        description="是否信任反代传入的 X-Real-IP / X-Forwarded-For 以解析真实客户端 IP",
    )
    daily_llm_token_budget: int = Field(
        default=0,
        ge=0,
        description="每日全局 LLM Token 配额上限（0 表示不限）",
    )
    daily_map_api_budget: int = Field(
        default=0,
        ge=0,
        description="每日全局地图 API 调用配额上限（0 表示不限）",
    )
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )
    frontend_dist_dir: str = Field(
        default="",
        description="可选：前端静态构建目录路径（用于单容器一体化部署）",
    )

    @property
    def effective_llm_mode(self) -> Literal["live", "mock"]:
        if self.llm_mode == "mock":
            return "mock"
        if self.llm_mode == "live":
            return "live"
        return "live" if _has_real_key(self.llm_api_key) else "mock"

    @property
    def effective_amap_mode(self) -> Literal["mcp", "mock"]:
        if self.amap_mode == "mock":
            return "mock"
        if self.amap_mode == "mcp":
            return "mcp"
        return "mcp" if _has_real_key(self.amap_api_key) else "mock"

    @property
    def effective_weather_mode(self) -> Literal["open_meteo", "amap", "mock"]:
        if self.weather_mode == "mock":
            return "mock"
        if self.weather_mode == "amap":
            return "amap"
        return "open_meteo"

    @property
    def effective_search_mode(self) -> Literal["bocha", "tavily", "duckduckgo", "mock"]:
        if self.search_mode == "mock":
            return "mock"
        if self.search_mode in ("bocha", "tavily", "duckduckgo"):
            return self.search_mode
        if _has_real_key(self.bocha_api_key):
            return "bocha"
        if _has_real_key(self.tavily_api_key):
            return "tavily"
        return "duckduckgo"

    @property
    def amap_mcp_endpoint(self) -> str:
        base = self.amap_mcp_url.rstrip("/")
        if "key=" in base:
            return base
        return f"{base}?key={self.amap_api_key.strip()}"

    def _resolve_path(self, raw_path: str) -> Path:
        p = Path(raw_path)
        if not p.is_absolute():
            p = BACKEND_ROOT / p
        return p

    @property
    def resolved_cache_db_path(self) -> Path:
        return self._resolve_path(self.cache_db_path)

    @property
    def resolved_app_db_path(self) -> Path:
        return self._resolve_path(self.app_db_path)

    @property
    def resolved_checkpoint_db_path(self) -> Path:
        return self._resolve_path(self.checkpoint_db_path)

    @property
    def resolved_frontend_dist_dir(self) -> Path | None:
        raw = self.frontend_dist_dir.strip()
        if not raw:
            return None
        return self._resolve_path(raw)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
