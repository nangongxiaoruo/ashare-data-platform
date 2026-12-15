"""全局配置：路径、抓取参数、股票池来源。所有可调项集中在此，避免脚本里硬编码。"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RAW = DATA / "raw"
KLINES = RAW / "klines"
PROCESSED = DATA / "processed"
SECURE = DATA / "secure"
REPORTS = ROOT / "reports"
FIGURES = REPORTS / "figures"
LOGS = ROOT / "logs"
KEYS = ROOT / "keys"

for _p in (DATA, RAW, KLINES, PROCESSED, SECURE, REPORTS, FIGURES, LOGS, KEYS):
    _p.mkdir(parents=True, exist_ok=True)


@dataclass(frozen=True)
class CrawlConfig:
    # 沪深300 成分（东方财富板块 BK0500），指数用 000300 / 000001
    universe_fs: str = "b:BK0500"
    universe_size: int = 300
    start: str = "2021-11-17"
    end: str = "2026-11-17"
    index_secids: tuple[tuple[str, str], ...] = (
        ("1.000300", "沪深300"),
        ("1.000001", "上证指数"),
    )
    qps: float = 4.0              # 令牌桶速率
    burst: int = 6                # 桶容量
    timeout: int = 15
    retries: int = 4
    backoff_base: float = 0.8
    jitter: float = 0.25
    # 若某个代码连续失败，跳过并记录，不阻塞整体
    max_consecutive_failures: int = 12


@dataclass(frozen=True)
class ModelConfig:
    train_days: int = 480         # 约两年交易日
    test_days: int = 60           # 每折测试窗口
    step_days: int = 60           # 滚动步长
    l2: float = 1e-3
    lr: float = 0.03
    epochs: int = 120
    cost_bps: float = 10.0        # 单边交易成本 0.1%
    horizon: int = 5              # 预测未来 5 个交易日
    rebalance_days: int = 5       # 每 5 个交易日调仓


@dataclass(frozen=True)
class AppConfig:
    host: str = "127.0.0.1"
    port: int = 8848
    cert_dir: Path = ROOT / "app" / "certs"
    master_key_env: str = "BIGDATA_MASTER_KEY"
    token_ttl: int = 3600
    rate_limit_per_min: int = 120
    roles: tuple[str, ...] = ("viewer", "analyst", "admin")


CFG = CrawlConfig()
MODEL_CFG = ModelConfig()
APP_CFG = AppConfig()

# 敏感字段（用于字段级加密 / 脱敏演示）
SENSITIVE_FIELDS = ("phone", "id_card", "email", "client_name")


def env_flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}
