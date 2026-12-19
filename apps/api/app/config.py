"""集中配置：全部来自仓库根目录 .env（不写死任何密钥）。"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: str = Field(default="local", alias="APP_ENV")
    app_timezone: str = Field(default="Asia/Shanghai", alias="APP_TIMEZONE")

    # ---- PostgreSQL ----
    postgres_host: str = Field(default="127.0.0.1", alias="POSTGRES_HOST")
    postgres_port: int = Field(default=5432, alias="POSTGRES_PORT")
    postgres_db: str = Field(default="hrfde", alias="POSTGRES_DB")
    postgres_user: str = Field(default="hrfde_app", alias="POSTGRES_USER")
    postgres_password: str = Field(default="", alias="POSTGRES_PASSWORD")
    database_url: str | None = Field(default=None, alias="DATABASE_URL")

    # ---- Redis ----
    redis_host: str = Field(default="127.0.0.1", alias="REDIS_HOST")
    redis_port: int = Field(default=6379, alias="REDIS_PORT")
    redis_password: str = Field(default="", alias="REDIS_PASSWORD")

    # ---- 对象存储（RustFS / S3 兼容）----
    s3_endpoint: str = Field(default="http://127.0.0.1:9000", alias="S3_ENDPOINT")
    s3_access_key: str = Field(default="", alias="S3_ACCESS_KEY")
    s3_secret_key: str = Field(default="", alias="S3_SECRET_KEY")
    s3_bucket: str = Field(default="hr-fde-files", alias="S3_BUCKET")
    s3_region: str = Field(default="us-east-1", alias="S3_REGION")

    # ---- 认证 ----
    jwt_secret: str = Field(default="", alias="JWT_SECRET")
    jwt_expires_minutes: int = Field(default=720, alias="JWT_EXPIRES_MINUTES")
    admin_email: str = Field(default="", alias="ADMIN_EMAIL")
    admin_password: str = Field(default="", alias="ADMIN_PASSWORD")

    # ---- 模型适配层（OpenAI 兼容 / MiniMax）；三项齐全才启用 ----
    llm_base_url: str = Field(default="", alias="LLM_BASE_URL")
    llm_api_key: str = Field(default="", alias="LLM_API_KEY")
    llm_model: str = Field(default="", alias="LLM_MODEL")
    llm_timeout_seconds: int = Field(default=120, alias="LLM_TIMEOUT_SECONDS")
    # 推理强度按单元配置，显式随请求发送（不依赖供应商默认值）
    # A1 默认档位经校准由 low 升为 medium（v0.3 证据：medium 多出“缺证据”事实卡，成本差约 1 分钱/次）
    llm_effort_a1: str = Field(default="medium", alias="LLM_EFFORT_A1")
    llm_effort_a2: str = Field(default="medium", alias="LLM_EFFORT_A2")
    llm_effort_a3: str = Field(default="medium", alias="LLM_EFFORT_A3")
    llm_effort_a4: str = Field(default="medium", alias="LLM_EFFORT_A4")
    llm_effort_a5: str = Field(default="medium", alias="LLM_EFFORT_A5")
    llm_effort_a6: str = Field(default="medium", alias="LLM_EFFORT_A6")
    llm_effort_a7: str = Field(default="medium", alias="LLM_EFFORT_A7")
    llm_effort_a8: str = Field(default="medium", alias="LLM_EFFORT_A8")
    # 输出上限（max_completion_tokens），按单元配置
    llm_max_completion_tokens_a1: int = Field(default=8000, alias="LLM_MAX_COMPLETION_TOKENS_A1")
    llm_max_completion_tokens_a2: int = Field(default=9000, alias="LLM_MAX_COMPLETION_TOKENS_A2")
    llm_max_completion_tokens_a3: int = Field(default=12000, alias="LLM_MAX_COMPLETION_TOKENS_A3")
    llm_max_completion_tokens_a4: int = Field(default=12000, alias="LLM_MAX_COMPLETION_TOKENS_A4")
    llm_max_completion_tokens_a5: int = Field(default=10000, alias="LLM_MAX_COMPLETION_TOKENS_A5")
    llm_max_completion_tokens_a6: int = Field(default=16000, alias="LLM_MAX_COMPLETION_TOKENS_A6")
    llm_max_completion_tokens_a7: int = Field(default=12000, alias="LLM_MAX_COMPLETION_TOKENS_A7")
    llm_max_completion_tokens_a8: int = Field(default=8000, alias="LLM_MAX_COMPLETION_TOKENS_A8")
    # [弃用] 旧的“累计运行次数”门槛：冒烟/守卫/重试不可计入，保留字段只为兼容旧 .env
    m4_eval_min_runs: int = Field(default=20, alias="M4_EVAL_MIN_RUNS")
    # 新的合格门槛：不同脱敏样本的完整 A1–A8 链路条数（每条需人工抽样结论）
    chain_target: int = Field(default=3, alias="CHAIN_TARGET")
    # 输出被截断时自动放大上限重试一次（上限翻倍，但不超过 24000）
    llm_truncation_bump_cap: int = Field(default=24000, alias="LLM_TRUNCATION_BUMP_CAP")
    # JSON 解析失败的最大重试次数（不含首次）
    llm_parse_retries: int = Field(default=2, alias="LLM_PARSE_RETRIES")
    # 单次请求失败重试次数（网络超时/429/5xx），0 表示不重试
    llm_max_retries: int = Field(default=2, alias="LLM_MAX_RETRIES")
    # 单个 Agent 运行的总时间预算（秒），超出后停止继续切块并记 flag
    llm_run_budget_seconds: int = Field(default=600, alias="LLM_RUN_BUDGET_SECONDS")
    # 成本估算单价（CNY / 百万 token），只用于估算，不代表账单
    llm_price_input_per_mtok: float = Field(default=1.0, alias="LLM_PRICE_INPUT_PER_MTOK")
    llm_price_cached_per_mtok: float = Field(default=0.1, alias="LLM_PRICE_CACHED_PER_MTOK")
    llm_price_output_per_mtok: float = Field(default=4.0, alias="LLM_PRICE_OUTPUT_PER_MTOK")
    llm_price_label: str = Field(default="MiniMax-M3.1-Flash 国内站公开价", alias="LLM_PRICE_LABEL")

    # ---- 登录安全 ----
    login_max_failures: int = Field(default=5, alias="LOGIN_MAX_FAILURES")
    login_lock_minutes: int = Field(default=15, alias="LOGIN_LOCK_MINUTES")

    # ---- 异步任务队列 ----
    run_queue_name: str = Field(default="hrfde:agent_runs", alias="RUN_QUEUE_NAME")
    worker_poll_seconds: int = Field(default=2, alias="WORKER_POLL_SECONDS")

    # ---- 上传 ----
    max_upload_bytes: int = Field(default=20 * 1024 * 1024, alias="MAX_UPLOAD_BYTES")
    # PDF 单文件页数上限：超过不解析，提示拆分后上传（0 表示不限制）
    max_pdf_pages: int = Field(default=50, alias="MAX_PDF_PAGES")

    @property
    def sqlalchemy_url(self) -> URL | str:
        if self.database_url:
            return self.database_url
        return URL.create(
            "postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )

    @property
    def redis_url(self) -> str:
        auth = f":{self.redis_password}@" if self.redis_password else ""
        return f"redis://{auth}{self.redis_host}:{self.redis_port}/0"

    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_base_url and self.llm_api_key and self.llm_model)

    def effort_for(self, unit: str) -> str:
        """按单元取推理强度；始终显式发送，不依赖供应商默认值（默认 max）。"""
        return {
            "A1": self.llm_effort_a1,
            "A2": self.llm_effort_a2,
            "A3": self.llm_effort_a3,
            "A4": self.llm_effort_a4,
            "A5": self.llm_effort_a5,
            "A6": self.llm_effort_a6,
            "A7": self.llm_effort_a7,
            "A8": self.llm_effort_a8,
        }.get(unit, "medium") or "medium"

    def max_completion_tokens_for(self, unit: str) -> int:
        return {
            "A1": self.llm_max_completion_tokens_a1,
            "A2": self.llm_max_completion_tokens_a2,
            "A3": self.llm_max_completion_tokens_a3,
            "A4": self.llm_max_completion_tokens_a4,
            "A5": self.llm_max_completion_tokens_a5,
            "A6": self.llm_max_completion_tokens_a6,
            "A7": self.llm_max_completion_tokens_a7,
            "A8": self.llm_max_completion_tokens_a8,
        }.get(unit, 8000) or 8000

    @property
    def auth_configured(self) -> bool:
        return bool(self.jwt_secret)

    @property
    def admin_seed_configured(self) -> bool:
        return bool(self.admin_email and self.admin_password)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
