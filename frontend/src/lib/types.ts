export type ColorSchemeMode = "red_up" | "green_up";
export type DataStatus = "Live" | "Cached" | "Mock";
export type StrategyProfileKey = "short_term" | "swing_trend" | "event_driven" | "custom";

export interface MarketIndex {
  symbol: string;
  name: string;
  price: number;
  change: number;
  pct_chg: number;
  amount: number;
}

export interface SentimentSnapshot {
  trade_date?: string;
  snapshot_time?: string;
  up_count: number;
  down_count: number;
  flat_count: number;
  limit_up_count: number;
  limit_down_count: number;
  broken_board_count: number;
  broken_board_rate: number;
  max_consecutive_boards: number;
  prev_limit_up_premium: number;
  total_market_amount: number;
  vol_change_ratio: number;
  sentiment_score: number;
  sentiment_cycle: string;
  data_source?: DataStatus | string;
}

export interface MarketOverview {
  indices: MarketIndex[];
  sentiment: SentimentSnapshot;
  data_status: DataStatus;
  shanghai_time: string;
  shanghai_display: string;
  trading_phase: string;
  trading_phase_label: string;
}

export interface StockInfo {
  symbol: string;
  name: string;
  market: string;
  industry: string;
  asset_type?: "stock" | "etf" | string;
  price_precision?: number;
  limit_pct?: number;
}

export interface WatchlistItem {
  id: number;
  symbol: string;
  name: string;
  market: string;
  group_tag: string;
  is_auction_core: boolean;
  notes: string;
  strategy_override: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface WatchlistResponse {
  items: WatchlistItem[];
  total: number;
  core_count: number;
  max_core_count: number;
  groups: string[];
}

export interface NewsItem {
  id: number;
  source: string;
  published_at: string | null;
  title: string;
  content: string;
  sentiment: "positive" | "neutral" | "negative" | string;
  impact_level: number;
  related_sectors: string[];
  related_stocks: Array<{ symbol: string; name: string }>;
  ai_summary: string;
  ai_processed: boolean;
}

export interface KLineBar {
  trade_date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  pre_close: number;
  pct_chg: number;
  volume: number;
  amount: number;
  turnover_rate: number;
  ma5: number | null;
  ma10: number | null;
  ma20: number | null;
  ma60: number | null;
  boll_upper: number | null;
  boll_mid: number | null;
  boll_lower: number | null;
  macd_dif: number | null;
  macd_dea: number | null;
  macd_hist: number | null;
  rsi14: number | null;
  kdj_k: number | null;
  kdj_d: number | null;
  kdj_j: number | null;
  vol_ratio: number | null;
}

export interface TechSignal {
  code: string;
  name: string;
  direction: "bullish" | "bearish" | "neutral";
  strength: string;
  detail: string;
}

export interface KeyLevels {
  support_levels: number[];
  resistance_levels: number[];
  invalidation_level: number | null;
}

export interface CapitalFlow {
  symbol: string;
  trade_date: string;
  main_net_inflow: number;
  main_net_ratio: number;
  super_large_net: number;
  large_net: number;
  medium_net: number;
  small_net: number;
  five_day_net_inflow: number;
  five_day_series: number[];
  margin_balance_change_pct: number;
}

export interface EventMarker {
  id: number;
  trade_date: string | null;
  title: string;
  sentiment: string;
  impact_level: number;
  summary: string;
}

export type ChartPeriod = "minute" | "5m" | "15m" | "30m" | "60m" | "daily" | "weekly" | "monthly";
export type AdjustMode = "qfq" | "hfq" | "none";
export type SubIndicator = "macd" | "kdj" | "rsi" | "none";

export interface KLineResponse {
  stock: StockInfo;
  period: string;
  adjust?: AdjustMode | string;
  data_status: DataStatus;
  flow_data_status?: DataStatus;
  bars: KLineBar[];
  latest: KLineBar;
  signals: TechSignal[];
  key_levels: KeyLevels;
  technical_score: number;
  capital_flow: CapitalFlow;
  event_markers: EventMarker[];
}

export interface MinutePoint {
  time: string;
  price: number;
  avg_price: number;
  volume: number;
  amount: number;
  pct_chg: number;
}

export interface OrderBookLevel {
  level: number;
  price: number;
  volume: number;
}

export interface TradeTick {
  time: string;
  price: number;
  volume: number;
  amount: number;
  side: "B" | "S" | "M" | string;
}

export interface OrderBookData {
  symbol: string;
  name: string;
  market: string;
  price: number;
  pre_close: number;
  open: number;
  high: number;
  low: number;
  change: number;
  pct_chg: number;
  volume: number;
  amount: number;
  turnover_rate: number;
  amplitude?: number;
  vol_ratio?: number;
  pe_ttm?: number;
  float_mv?: number;
  total_mv?: number;
  outer_vol: number;
  inner_vol: number;
  bids: OrderBookLevel[];
  asks: OrderBookLevel[];
  bid1?: number;
  bid1_vol?: number;
  ask1?: number;
  ask1_vol?: number;
  bid_ask_diff: number;
  bid_ask_ratio: number;
  ticks?: TradeTick[];
  data_source?: string;
}

export interface MinuteResponse {
  stock: StockInfo;
  trade_date: string;
  pre_close: number;
  points: MinutePoint[];
  quote: OrderBookData | null;
  data_status: DataStatus;
  provider: string;
  updated_at: string;
}

export interface OrderBookResponse {
  stock: StockInfo;
  data_status: DataStatus;
  provider: string;
  updated_at: string;
  book: OrderBookData;
}

export interface BatchQuotesResponse {
  data_status: DataStatus;
  updated_at: string;
  items: OrderBookData[];
}

export interface SectorRankItem {
  name: string;
  pct_chg: number;
  main_net_inflow: number;
  up_count: number;
  down_count: number;
  leader_symbol: string;
  leader_name: string;
  leader_pct_chg: number;
}

export interface LimitUpLadderItem {
  symbol: string;
  name: string;
  consecutive_boards: number;
  industry: string;
  first_seal_time: string;
  seal_amount: number;
  pct_chg: number;
  turnover_rate: number;
  amount: number;
}

export interface BrokenPoolItem {
  symbol: string;
  name: string;
  industry: string;
  pct_chg: number;
  broken_count: number;
  turnover_rate: number;
  amount: number;
}

export interface LimitDownPoolItem {
  symbol: string;
  name: string;
  industry: string;
  pct_chg: number;
  turnover_rate: number;
  amount: number;
}

export interface MarketDepthResponse {
  trade_date: string;
  data_status: DataStatus;
  updated_at: string;
  industries: SectorRankItem[];
  concepts: SectorRankItem[];
  limit_up_ladder: LimitUpLadderItem[];
  broken_pool: BrokenPoolItem[];
  limit_down_pool: LimitDownPoolItem[];
}

export interface BoardMetrics {
  symbol: string;
  name: string;
  price: number;
  pre_close: number;
  open: number;
  high: number;
  low: number;
  pct_chg: number;
  limit_pct: number;
  limit_up_price: number | null;
  limit_down_price: number | null;
  dist_to_limit_up_pct: number | null;
  dist_to_limit_down_pct: number | null;
  is_limit_up: boolean;
  is_limit_down: boolean;
  touched_limit_up: boolean;
  touched_limit_down: boolean;
  is_broken_board: boolean;
  seal_amount: number;
  seal_to_amount_ratio: number;
  vwap: number | null;
  vwap_dev_pct: number;
  turnover_rate: number;
  vol_ratio: number;
  float_mv: number;
  total_mv: number;
  amount: number;
}

export interface ShortTermLiveSignal {
  symbol: string;
  name: string;
  alert_type: string;
  label: string;
  badge: string;
  direction: "bullish" | "bearish" | "neutral" | string;
  tone: "attack" | "danger" | string;
  message: string;
  trigger_price: number;
  trigger_pct: number;
  triggered_at: string;
}

export interface RealtimeSnapshotResponse {
  stock: StockInfo;
  trade_date: string;
  updated_at: string;
  data_status: DataStatus;
  minute: MinuteResponse;
  orderbook: OrderBookResponse;
  board_metrics: BoardMetrics;
  live_signals: ShortTermLiveSignal[];
}

export interface ShortTermSentinelConfig {
  enabled: boolean;
  scope: "watchlist" | "core";
  enabled_types: string[];
  surge_threshold_pct: number;
  block_order_wan: number;
  seal_warn_wan: number;
  cooldown_minutes: number;
  push_web: boolean;
  push_webhook: boolean;
}

export interface ShortTermSignalCatalogItem {
  key: string;
  label: string;
  direction: string;
  tone: string;
  badge: string;
}

export interface PriceAlertRule {
  id: number;
  symbol: string;
  name: string;
  alert_type: string;
  alert_type_label?: string;
  threshold: number;
  enabled: boolean;
  cooldown_minutes: number;
  channels: string[];
  note: string;
  last_triggered_at: string | null;
  created_at: string | null;
}

export interface AlertEventItem {
  id: number;
  alert_id: number | null;
  symbol: string;
  name: string;
  alert_type: string;
  label?: string;
  badge?: string;
  direction?: "bullish" | "bearish" | "neutral" | string;
  tone?: "attack" | "danger" | string;
  message: string;
  trigger_price: number | null;
  trigger_pct: number | null;
  channels_notified: string[];
  triggered_at: string | null;
}

export interface DimensionWeights {
  news: number;
  sentiment: number;
  capital: number;
  technical: number;
}

export interface StrategyPreset {
  key: StrategyProfileKey;
  label: string;
  short_label: string;
  description: string;
  weights: DimensionWeights;
  persona: string;
  focus_points: string[];
}

export interface TrendScenario {
  label: string;
  probability: number;
  target_range: string;
  trigger_condition: string;
  description: string;
}

export interface AnalysisResult {
  signal_id: number | null;
  trade_date: string;
  stock: StockInfo;
  strategy_profile: StrategyProfileKey;
  strategy_label: string;
  data_status: DataStatus;
  overall_score: number;
  signal_direction: "bullish" | "neutral" | "bearish";
  dimension_scores: DimensionWeights;
  weights_used: DimensionWeights;
  trend_scenarios: {
    bullish: TrendScenario;
    neutral: TrendScenario;
    bearish: TrendScenario;
  };
  key_levels: KeyLevels;
  reasoning: string;
  ai_summary: string;
  analysis_mode: "llm" | "rule_fallback";
}

export interface AuctionTick {
  tick_time: string;
  price: number;
  pre_close: number;
  pct_chg: number;
  volume: number;
  amount: number;
  phase: string;
}

export interface AuctionCoreStock {
  symbol: string;
  name: string;
  pre_close: number | null;
  open_price: number | null;
  gap_pct: number | null;
  auction_volume: number | null;
  auction_amount: number | null;
  auction_amt_ratio: number | null;
  peak_915_920_pct: number | null;
  price_920: number | null;
  price_925: number | null;
  pre_drop_flag: boolean | null;
  late_surge_flag: boolean | null;
  auction_tag: string | null;
  auction_source: string | null;
  ticks: AuctionTick[];
}

export interface ClosingAnomaly {
  symbol: string;
  name: string;
  price_1457: number | null;
  close_price_1500: number | null;
  closing_auction_dev: number | null;
  closing_anomaly_type: string | null;
}

export interface AuctionRadarResponse {
  trade_date: string;
  market_summary: {
    trade_date: string;
    prev_limit_up_avg_gap: number;
    auction_limit_up_count: number;
    auction_limit_down_count: number;
    high_open_ratio: number;
    low_open_ratio: number;
    flat_open_ratio: number;
    market_auction_label: string;
    ai_briefing_text: string;
    ai_briefing_json: {
      regime?: string;
      summary_text?: string;
      action_guidance?: string;
      highlights?: string[];
      risk_alerts?: string[];
      mode?: string;
    };
    data_source: string;
  } | null;
  core_stocks: AuctionCoreStock[];
  closing_anomalies: ClosingAnomaly[];
}

export interface StatsSummaryResponse {
  kpi: {
    sample_count: number;
    pending_count: number;
    excluded_untradeable_count: number;
    low_sample_warning: boolean;
    gross_win_rate: number;
    net_win_rate: number;
    avg_win_pct: number;
    avg_loss_pct: number;
    profit_loss_ratio: number | null;
    expectancy_pct: number;
    profit_factor: number | null;
    max_losing_streak: number;
    max_drawdown_pct: number;
    total_return_pct: number;
    return_horizon: string;
    fee_rate: number;
    exclude_untradeable: boolean;
    equity_curve: Array<{
      trade_date: string;
      symbol: string;
      name: string;
      strategy_profile: string;
      gross_ret_pct: number;
      net_ret_pct: number;
      nav: number;
      cum_return_pct: number;
      drawdown_pct: number;
    }>;
  };
  breakdowns: {
    by_strategy: BreakdownRow[];
    by_sentiment_cycle: BreakdownRow[];
    by_gap_bucket: BreakdownRow[];
    by_turnover_bucket: BreakdownRow[];
    by_vol_ratio_bucket: BreakdownRow[];
  };
}

export interface BreakdownRow {
  bucket: string;
  sample_count: number;
  gross_win_rate: number;
  net_win_rate: number;
  expectancy_pct: number;
  profit_loss_ratio: number | null;
  profit_factor: number | null;
}

export interface SampleMetricRow {
  trade_date: string;
  symbol: string;
  name: string;
  open: number;
  close: number;
  pct_chg: number;
  gap_pct: number | null;
  auction_amt_ratio: number | null;
  auction_source: string | null;
  closing_auction_dev: number | null;
  volume: number;
  amount: number;
  turnover_rate: number;
  vol_ratio: number;
  is_limit_up: boolean;
  is_one_word_board: boolean;
  consecutive_boards: number;
  sentiment_cycle: string | null;
  market_sentiment_score: number | null;
  strategy_profile: string | null;
  overall_score: number | null;
  signal_direction: string | null;
  ret_t1_open: number | null;
  ret_t1_close: number | null;
  ret_t1_intraday: number | null;
  ret_t1_high: number | null;
  ret_t1_low: number | null;
  ret_t3_close: number | null;
  ret_t5_close: number | null;
  max_gain_3d: number | null;
  max_dd_3d: number | null;
  t1_open_untradeable: boolean | null;
}

export interface ReviewNote {
  id: number;
  trade_date: string;
  symbol: string | null;
  signal_id: number | null;
  title: string;
  content: string;
  tags: string[];
  created_at: string | null;
}
