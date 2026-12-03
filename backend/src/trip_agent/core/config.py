from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[3]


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
    llm_temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    llm_timeout_seconds: float = Field(default=60.0, gt=0)

    # 高德地图 MCP 配置
    amap_api_key: str = Field(default="", description="高德开放平台 Web 服务 Key")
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

    # 缓存配置
    cache_db_path: str = Field(default="./data/cache.db")
    cache_ttl_seconds: int = Field(default=86400, ge=0)

    # 服务配置
    app_host: str = Field(default="127.0.0.1")
    app_port: int = Field(default=8000)
    log_level: str = Field(default="INFO")

    @property
    def effective_amap_mode(self) -> Literal["mcp", "mock"]:
        if self.amap_mode == "mock":
            return "mock"
        if self.amap_mode == "mcp":
            return "mcp"
        return "mcp" if self.amap_api_key.strip() else "mock"

    @property
    def amap_mcp_endpoint(self) -> str:
        base = self.amap_mcp_url.rstrip("/")
        if "key=" in base:
            return base
        return f"{base}?key={self.amap_api_key.strip()}"

    @property
    def resolved_cache_db_path(self) -> Path:
        p = Path(self.cache_db_path)
        if not p.is_absolute():
            p = BACKEND_ROOT / p
        return p


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
