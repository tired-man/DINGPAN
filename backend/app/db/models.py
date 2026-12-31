"""SQLAlchemy ORM models compatible with both SQLite and PostgreSQL.

Design invariants:
1. Objective daily market facts (`daily_stock_metrics`) are strictly separated
   from subjective strategy / AI predictions (`strategy_signals`).
2. Missing call-auction fields on `daily_stock_metrics` MUST stay NULL (never 0)
   and record `auction_source`.
3. Every date/time table defines deterministic unique constraints to support
   idempotent dialect-aware UPSERTs across SQLite and PostgreSQL.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    Float,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.db.types import ShanghaiDateTime
from app.timezone import now_shanghai


class Base(DeclarativeBase):
    pass


class Watchlist(Base):
    """自选股表（含核心高频竞价监控池标记，业务限制 <= 20 只）。"""

    __tablename__ = "watchlist"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(12), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    market: Mapped[str] = mapped_column(String(8), nullable=False, default="SZ")
    group_tag: Mapped[str] = mapped_column(String(64), nullable=False, default="默认自选", index=True)
    is_auction_core: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    strategy_override: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(ShanghaiDateTime, nullable=False, default=now_shanghai)
    updated_at: Mapped[datetime] = mapped_column(
        ShanghaiDateTime, nullable=False, default=now_shanghai, onupdate=now_shanghai
    )


class NewsItem(Base):
    """快讯与 AI 打标表（按 content_hash 幂等去重）。"""

    __tablename__ = "news_items"
    __table_args__ = (
        Index("ix_news_published_impact", "published_at", "impact_level"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="cls")
    published_at: Mapped[datetime] = mapped_column(ShanghaiDateTime, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    sentiment: Mapped[str] = mapped_column(String(16), nullable=False, default="neutral")
    impact_level: Mapped[int] = mapped_column(Integer, nullable=False, default=2, index=True)
    related_sectors_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    related_stocks_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    ai_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    ai_processed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(ShanghaiDateTime, nullable=False, default=now_shanghai)


class MarketSentimentSnapshot(Base):
    """全市场情绪快照表。"""

    __tablename__ = "market_sentiment_snapshots"
    __table_args__ = (
        UniqueConstraint("trade_date", "snapshot_bucket", name="uq_sentiment_date_bucket"),
        Index("ix_sentiment_date_time", "trade_date", "snapshot_time"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    snapshot_bucket: Mapped[str] = mapped_column(String(16), nullable=False)  # e.g. '09:30', '14:30', '15:00'
    snapshot_time: Mapped[datetime] = mapped_column(ShanghaiDateTime, nullable=False, index=True)
    up_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    down_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    flat_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    limit_up_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    limit_down_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    broken_board_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    broken_board_rate: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)  # percentage 0-100
    max_consecutive_boards: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    prev_limit_up_premium: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)  # percentage
    total_market_amount: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)  # RMB Yuan
    vol_change_ratio: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)  # ratio vs prev day
    sentiment_score: Mapped[float] = mapped_column(Float, nullable=False, default=50.0)  # 0-100
    sentiment_cycle: Mapped[str] = mapped_column(String(16), nullable=False, default="修复")
    data_source: Mapped[str] = mapped_column(String(16), nullable=False, default="mock")


class AuctionTick(Base):
    """集合竞价 9:15-9:25 盘前分时及 14:57-15:00 尾盘竞价过程留档表。"""

    __tablename__ = "auction_ticks"
    __table_args__ = (
        UniqueConstraint("trade_date", "symbol", "tick_time", name="uq_auction_tick_date_sym_time"),
        Index("ix_auction_ticks_date_sym", "trade_date", "symbol"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(String(12), nullable=False, index=True)
    tick_time: Mapped[str] = mapped_column(String(8), nullable=False)  # 'HH:MM:SS'
    price: Mapped[float] = mapped_column(Float, nullable=False)
    pre_close: Mapped[float] = mapped_column(Float, nullable=False)
    pct_chg: Mapped[float] = mapped_column(Float, nullable=False)  # percentage
    volume: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)  # hands
    amount: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)  # yuan
    unmatched_volume: Mapped[float | None] = mapped_column(Float, nullable=True)
    phase: Mapped[str] = mapped_column(String(24), nullable=False, default="locked_920_925")
    data_source: Mapped[str] = mapped_column(String(32), nullable=False, default="mock")
    recorded_at: Mapped[datetime] = mapped_column(ShanghaiDateTime, nullable=False, default=now_shanghai)


class AuctionSnapshot(Base):
    """集合竞价 9:25 早盘定盘与 15:00 尾盘定盘个股快照表。"""

    __tablename__ = "auction_snapshots"
    __table_args__ = (
        UniqueConstraint("trade_date", "symbol", name="uq_auction_snapshot_date_sym"),
        Index("ix_auction_snapshots_date", "trade_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(String(12), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    pre_close: Mapped[float | None] = mapped_column(Float, nullable=True)
    open_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    gap_pct: Mapped[float | None] = mapped_column(Float, nullable=True)  # percentage
    auction_volume: Mapped[float | None] = mapped_column(Float, nullable=True)  # hands
    auction_amount: Mapped[float | None] = mapped_column(Float, nullable=True)  # yuan
    prev_day_amount: Mapped[float | None] = mapped_column(Float, nullable=True)  # yuan
    auction_amt_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)  # percentage (%)
    peak_915_920_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    price_920: Mapped[float | None] = mapped_column(Float, nullable=True)
    price_925: Mapped[float | None] = mapped_column(Float, nullable=True)
    pre_drop_flag: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    late_surge_flag: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    price_1457: Mapped[float | None] = mapped_column(Float, nullable=True)
    close_price_1500: Mapped[float | None] = mapped_column(Float, nullable=True)
    closing_auction_dev: Mapped[float | None] = mapped_column(Float, nullable=True)  # percentage (%)
    closing_anomaly_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    auction_tag: Mapped[str | None] = mapped_column(String(64), nullable=True)
    auction_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        ShanghaiDateTime, nullable=False, default=now_shanghai, onupdate=now_shanghai
    )


class AuctionMarketSummary(Base):
    """每日 9:25 全市场集合竞价情绪定性与 9:26 AI 早盘竞价简报留档。"""

    __tablename__ = "auction_market_summaries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_date: Mapped[date] = mapped_column(Date, unique=True, nullable=False, index=True)
    prev_limit_up_avg_gap: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    auction_limit_up_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    auction_limit_down_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    high_open_ratio: Mapped[float] = mapped_column(Float, nullable=False, default=50.0)  # percentage
    low_open_ratio: Mapped[float] = mapped_column(Float, nullable=False, default=50.0)  # percentage
    flat_open_ratio: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    market_auction_label: Mapped[str] = mapped_column(String(32), nullable=False, default="良性分歧")
    ai_briefing_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    ai_briefing_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    data_source: Mapped[str] = mapped_column(String(32), nullable=False, default="mock")
    created_at: Mapped[datetime] = mapped_column(ShanghaiDateTime, nullable=False, default=now_shanghai)
    updated_at: Mapped[datetime] = mapped_column(
        ShanghaiDateTime, nullable=False, default=now_shanghai, onupdate=now_shanghai
    )


class DailyStockMetric(Base):
    """客观日度事实宽表（严禁混存策略主观预测，唯一键 (trade_date, symbol)）。"""

    __tablename__ = "daily_stock_metrics"
    __table_args__ = (
        UniqueConstraint("trade_date", "symbol", name="uq_daily_metrics_date_sym"),
        Index("ix_daily_metrics_sym_date", "symbol", "trade_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(String(12), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False, default="")

    # 基础与量价（含复权因子与后复权价）
    open: Mapped[float] = mapped_column(Float, nullable=False)
    high: Mapped[float] = mapped_column(Float, nullable=False)
    low: Mapped[float] = mapped_column(Float, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)
    pre_close: Mapped[float] = mapped_column(Float, nullable=False)
    pct_chg: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)  # percentage
    volume: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)  # hands (手)
    amount: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)  # yuan (元)
    turnover_rate: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)  # %
    vol_ratio: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    amplitude: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)  # %
    adj_factor: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    hfq_open: Mapped[float | None] = mapped_column(Float, nullable=True)
    hfq_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    hfq_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    hfq_close: Mapped[float | None] = mapped_column(Float, nullable=True)

    # 涨跌停与状态
    is_limit_up: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_limit_down: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_broken_board: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_one_word_board: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    consecutive_boards: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_suspended: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # 竞价快照字段（缺失严格保留 NULL，严禁用 0 填充，并附 auction_source）
    gap_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    auction_volume: Mapped[float | None] = mapped_column(Float, nullable=True)
    auction_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    auction_amt_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)  # %
    pre_drop_flag: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    late_surge_flag: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    closing_auction_dev: Mapped[float | None] = mapped_column(Float, nullable=True)  # %
    auction_source: Mapped[str | None] = mapped_column(String(32), nullable=True)

    # 大环境快照
    market_sentiment_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    sentiment_cycle: Mapped[str | None] = mapped_column(String(16), nullable=True)
    market_vol_change_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)

    # 自动回填前瞻收益（跳过停牌、基于复权价，单位均为百分比 %，缺失留 NULL）
    ret_t1_open: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_t1_close: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_t1_intraday: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_t1_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_t1_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_t3_close: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_t5_close: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_gain_3d: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_dd_3d: Mapped[float | None] = mapped_column(Float, nullable=True)
    t1_open_untradeable: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    returns_settled_at: Mapped[datetime | None] = mapped_column(ShanghaiDateTime, nullable=True)

    created_at: Mapped[datetime] = mapped_column(ShanghaiDateTime, nullable=False, default=now_shanghai)
    updated_at: Mapped[datetime] = mapped_column(
        ShanghaiDateTime, nullable=False, default=now_shanghai, onupdate=now_shanghai
    )


class StrategySignal(Base):
    """策略触发与 AI 推演流水表（与客观事实表分离）。"""

    __tablename__ = "strategy_signals"
    __table_args__ = (
        Index("ix_signals_date_sym_profile", "trade_date", "symbol", "strategy_profile"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(ShanghaiDateTime, nullable=False, default=now_shanghai, index=True)
    symbol: Mapped[str] = mapped_column(String(12), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    strategy_profile: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    signal_source: Mapped[str] = mapped_column(String(32), nullable=False, default="ai_analysis")
    signal_direction: Mapped[str] = mapped_column(String(16), nullable=False, default="neutral")
    overall_score: Mapped[float] = mapped_column(Float, nullable=False, default=50.0)
    dimension_scores_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    weights_snapshot_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    entry_basis: Mapped[str] = mapped_column(String(16), nullable=False, default="t_close")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", index=True)
    ai_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    ai_result_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    metrics_snapshot_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    dedup_key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)


class AppSetting(Base):
    """系统偏好与自定义策略权重持久化表（严禁存储敏感密钥）。"""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    updated_at: Mapped[datetime] = mapped_column(
        ShanghaiDateTime, nullable=False, default=now_shanghai, onupdate=now_shanghai
    )


class ReviewNote(Base):
    """交易复盘记录表（纳入 JSON 配置脱敏导出/导入）。"""

    __tablename__ = "review_notes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    symbol: Mapped[str | None] = mapped_column(String(12), nullable=True, index=True)
    signal_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    tags_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_at: Mapped[datetime] = mapped_column(ShanghaiDateTime, nullable=False, default=now_shanghai)
    updated_at: Mapped[datetime] = mapped_column(
        ShanghaiDateTime, nullable=False, default=now_shanghai, onupdate=now_shanghai
    )


class StockDirectory(Base):
    """全市场 A 股代码映射表（用于自选导入核验、代码补全与股票快搜）。"""

    __tablename__ = "stock_directory"

    symbol: Mapped[str] = mapped_column(String(12), primary_key=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    market: Mapped[str] = mapped_column(String(8), nullable=False, default="SZ")
    industry: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(
        ShanghaiDateTime, nullable=False, default=now_shanghai, onupdate=now_shanghai
    )


class PriceAlert(Base):
    """盘中价格/涨跌幅/量比异动告警规则表。"""

    __tablename__ = "price_alerts"
    __table_args__ = (Index("ix_price_alerts_sym_enabled", "symbol", "enabled"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(12), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    alert_type: Mapped[str] = mapped_column(String(24), nullable=False)  # price_above|price_below|pct_above|pct_below|vol_ratio_above
    threshold: Mapped[float] = mapped_column(Float, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    cooldown_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    channels_json: Mapped[str] = mapped_column(Text, nullable=False, default='["web","webhook"]')
    note: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    last_triggered_at: Mapped[datetime | None] = mapped_column(ShanghaiDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(ShanghaiDateTime, nullable=False, default=now_shanghai)
    updated_at: Mapped[datetime] = mapped_column(
        ShanghaiDateTime, nullable=False, default=now_shanghai, onupdate=now_shanghai
    )


class AlertEvent(Base):
    """盘中告警触发历史流水表。"""

    __tablename__ = "alert_events"
    __table_args__ = (Index("ix_alert_events_time", "triggered_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    alert_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    symbol: Mapped[str] = mapped_column(String(12), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    alert_type: Mapped[str] = mapped_column(String(24), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    trigger_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    trigger_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    channels_notified_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    triggered_at: Mapped[datetime] = mapped_column(ShanghaiDateTime, nullable=False, default=now_shanghai)
