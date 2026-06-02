from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Inctrl Trader"
    environment: str = "local"
    database_url: str
    log_level: str = "INFO"

    trading_mode: str = "paper"
    live_trading_enabled: bool = False
    paper_trading_enabled: bool = True
    paper_initial_eur: float = Field(default=500.0, gt=0)

    bitvavo_api_key: str = ""
    bitvavo_api_secret: str = ""
    bitvavo_rest_url: str = "https://api.bitvavo.com/v2"
    exchange_request_timeout_seconds: float = Field(default=10.0, gt=0)

    default_timezone: str = "Europe/Amsterdam"
    asset_whitelist: str = (
        "BTC-EUR,ETH-EUR,SOL-EUR,XRP-EUR,ADA-EUR,DOGE-EUR,AVAX-EUR,DOT-EUR,LINK-EUR"
    )
    stablecoin_symbols: str = "USDT,USDC,DAI,FDUSD,TUSD"

    max_position_size_eur: float = Field(default=100.0, gt=0)
    max_open_positions: int = Field(default=5, ge=1)
    max_trades_per_day: int = Field(default=10, ge=0)
    max_trades_per_asset_per_day: int = Field(default=3, ge=0)
    max_daily_loss_eur: float = Field(default=50.0, ge=0)
    max_weekly_loss_eur: float = Field(default=150.0, ge=0)
    max_spread_bps: float = Field(default=50.0, gt=0)
    market_data_stale_seconds: float = Field(default=120.0, gt=0)
    paper_min_confidence_score: float = Field(default=0.6, ge=0, le=1)
    max_clock_drift_ms: int = Field(default=2000, gt=0)
    max_exchange_latency_ms: int = Field(default=3000, gt=0)
    max_consecutive_losses: int = Field(default=5, ge=0)
    kill_switch_default: bool = False
    paper_trade_fee_rate: float = Field(default=0.0025, ge=0)

    backtest_fee_rate: float = Field(default=0.0025, ge=0)
    backtest_spread_bps: float = Field(default=10.0, ge=0)
    backtest_slippage_bps: float = Field(default=5.0, ge=0)
    backtest_fast_ma_period: int = Field(default=5, ge=2)
    backtest_slow_ma_period: int = Field(default=20, ge=3)
    backtest_initial_eur: float = Field(default=500.0, gt=0)

    walk_forward_train_ratio: float = Field(default=0.7, gt=0, lt=1)
    walk_forward_max_drawdown_penalty: float = Field(default=0.5, ge=0, le=1)
    walk_forward_min_sample_size: int = Field(default=20, ge=1)

    evidence_min_backtest_score: float = Field(default=0.1, ge=0)
    evidence_min_walk_forward_score: float = Field(default=0.05, ge=0)
    evidence_min_sample_size: int = Field(default=20, ge=1)
    evidence_min_confidence_level: float = Field(default=0.6, ge=0, le=1)
    evidence_min_profit_factor: float = Field(default=1.0, ge=0)

    historical_candle_limit: int = Field(default=500, ge=1, le=1440)

    alpha_benchmark_market: str = "BTC-EUR"
    alpha_timeframe: str = "1h"
    alpha_relative_strength_lookback: int = Field(default=20, ge=5)
    alpha_min_conviction_score: float = Field(default=65.0, ge=0, le=100)
    alpha_weak_opportunity_threshold: float = Field(default=40.0, ge=0, le=100)
    alpha_conviction_weight_relative_strength: float = Field(default=0.20, ge=0, le=1)
    alpha_conviction_weight_catalyst: float = Field(default=0.15, ge=0, le=1)
    alpha_conviction_weight_narrative: float = Field(default=0.15, ge=0, le=1)
    alpha_conviction_weight_liquidity: float = Field(default=0.15, ge=0, le=1)
    alpha_conviction_weight_historical_evidence: float = Field(default=0.20, ge=0, le=1)
    alpha_conviction_weight_risk: float = Field(default=0.15, ge=0, le=1)
    alpha_rug_risk_block_threshold: float = Field(default=70.0, ge=0, le=100)
    alpha_min_volume_24h_eur: float = Field(default=10000.0, ge=0)
    alpha_liquidity_spread_penalty_bps: float = Field(default=30.0, ge=0)
    alpha_narrative_risk_budget_pct: float = Field(default=0.40, gt=0, le=1)
    alpha_upgrade_min_growth_delta: float = Field(default=0.05, ge=0)
    alpha_catalyst_volume_spike_ratio: float = Field(default=1.5, gt=1)
    alpha_catalyst_breakout_lookback: int = Field(default=10, ge=3)
    alpha_tier_1_markets: str = "BTC-EUR,ETH-EUR"
    alpha_tier_2_markets: str = "SOL-EUR,LINK-EUR,AVAX-EUR"
    alpha_growth_conviction_weight: float = Field(default=0.50, ge=0, le=1)
    alpha_growth_relative_strength_weight: float = Field(default=0.30, ge=0, le=1)
    alpha_growth_evidence_weight: float = Field(default=0.20, ge=0, le=1)

    regime_lookback_bars: int = Field(default=30, ge=10)
    regime_bull_return_threshold: float = Field(default=0.05, ge=0)
    regime_bear_return_threshold: float = Field(default=-0.05, le=0)
    regime_sideways_abs_return: float = Field(default=0.02, ge=0)
    regime_high_volatility_threshold: float = Field(default=0.04, gt=0)
    regime_low_volatility_threshold: float = Field(default=0.015, gt=0)
    regime_risk_off_opportunity_multiplier: float = Field(default=0.50, ge=0, le=1)
    macro_risk_off_sentiment_threshold: float = Field(default=-0.40, ge=-1, le=1)
    macro_risk_off_impact_hints: str = "risk_off,geopolitical,regulatory,liquidity_crisis"
    correlation_lookback_bars: int = Field(default=30, ge=10)
    correlation_high_threshold: float = Field(default=0.70, ge=0, le=1)
    correlation_allocation_penalty: float = Field(default=0.50, ge=0, le=1)
    correlation_cluster_markets: str = "BTC-EUR,ETH-EUR,SOL-EUR,AVAX-EUR,ADA-EUR,DOT-EUR"
    drawdown_protection_start_pct: float = Field(default=0.05, ge=0, le=1)
    drawdown_protection_max_pct: float = Field(default=0.20, ge=0, le=1)
    drawdown_position_scale_min: float = Field(default=0.25, ge=0, le=1)
    capital_promotion_tiers_eur: str = "300,1000,5000,15000,50000"
    risk_profile_default: str = "survival"

    regime_min_candles: int = Field(default=20, ge=5)
    regime_panic_drawdown_threshold: float = Field(default=0.10, ge=0)
    regime_recovery_bounce_threshold: float = Field(default=0.05, ge=0)
    regime_insufficient_data_multiplier: float = Field(default=0.50, ge=0, le=1)
    exchange_degraded_latency_ms: int = Field(default=2000, gt=0)
    exchange_score_multiplier_degraded: float = Field(default=0.60, ge=0, le=1)
    flash_crash_threshold_pct: float = Field(default=0.08, ge=0)
    data_quality_min_volume_24h_eur: float = Field(default=5000.0, ge=0)
    data_quality_volume_tier1_min_eur: float = Field(default=50000.0, ge=0)
    data_quality_volume_tier2_min_eur: float = Field(default=25000.0, ge=0)
    data_quality_volume_tier3_min_eur: float = Field(default=10000.0, ge=0)
    data_quality_volume_tier4_min_eur: float = Field(default=5000.0, ge=0)
    data_quality_volume_peer_ratio: float = Field(default=0.02, ge=0, le=1)
    data_quality_adaptive_spread_enabled: bool = True
    data_quality_spread_tier1_bps: float = Field(default=30.0, gt=0)
    data_quality_spread_tier2_bps: float = Field(default=40.0, gt=0)
    data_quality_spread_tier3_bps: float = Field(default=50.0, gt=0)
    data_quality_spread_tier4_bps: float = Field(default=80.0, gt=0)
    data_quality_global_failure_threshold_percent: float = Field(default=0.50, gt=0, le=1)
    data_quality_abnormal_volume_blocks: bool = False
    data_quality_require_btc_for_global_regime: bool = True
    data_quality_require_eth_for_global_regime: bool = True
    drawdown_block_new_entries_pct: float = Field(default=0.10, ge=0, le=1)
    correlation_insufficient_penalty: float = Field(default=0.70, ge=0, le=1)
    risk_small_account_eur: float = Field(default=1000.0, gt=0)
    risk_large_account_eur: float = Field(default=10000.0, gt=0)
    capital_promotion_min_decisions: int = Field(default=50, ge=0)
    capital_promotion_min_trades: int = Field(default=20, ge=0)
    fi_use_ranked_growth_for_timeline: bool = True
    fi_cash_drag_factor: float = Field(default=0.0, ge=0, le=1)

    fi_target_annual_net_income_eur: float = Field(default=24000.0, gt=0)
    fi_expected_return_min: float = Field(default=0.08, ge=0)
    fi_expected_return_max: float = Field(default=0.15, ge=0)
    fi_safe_withdrawal_rate: float = Field(default=0.04, gt=0, le=1)
    allocation_min_growth_score: float = Field(default=40.0, ge=0, le=100)
    allocation_max_deploy_pct: float = Field(default=0.85, gt=0, le=1)
    allocation_top_opportunity_boost: float = Field(default=1.50, gt=1)
    idle_cash_min_pct: float = Field(default=0.50, ge=0, le=1)
    idle_defensive_allocation_pct: float = Field(default=0.30, ge=0, le=1)
    idle_defensive_markets: str = "BTC-EUR,ETH-EUR"
    position_sizing_max_single_pct: float = Field(default=0.25, gt=0, le=1)

    ai_enabled: bool = False
    ai_provider: str = "openai"
    ai_model: str = "gpt-4o-mini"
    ai_api_key: str = ""
    ai_request_timeout_seconds: float = Field(default=15.0, gt=0)
    ai_min_confidence: float = Field(default=0.60, ge=0, le=1)
    ai_max_context_age_minutes: int = Field(default=240, ge=1)
    ai_allow_low_confidence: bool = False

    worker_enabled: bool = False
    worker_cycle_interval_seconds: float = Field(default=60.0, gt=0)

    decision_analytics_near_miss_pct: float = Field(default=0.10, ge=0, le=1)
    decision_analytics_summary_limit: int = Field(default=200, ge=10, le=2000)

    event_similarity_min_score: float = Field(default=0.35, ge=0, le=1)
    event_similarity_result_limit: int = Field(default=10, ge=1, le=100)
    event_impact_min_samples: int = Field(default=3, ge=1)
    event_intelligence_horizon_days: int = Field(default=7, ge=1)
    event_intelligence_moderate_move_pct: float = Field(default=2.0, ge=0)
    event_catalyst_adjustment_max: float = Field(default=8.0, ge=0, le=25)
    event_narrative_adjustment_max: float = Field(default=6.0, ge=0, le=25)
    event_evidence_adjustment_max: float = Field(default=10.0, ge=0, le=25)

    performance_min_trades_for_readiness: int = Field(default=10, ge=0)
    performance_min_decisions_for_readiness: int = Field(default=20, ge=0)
    performance_min_signals_for_readiness: int = Field(default=20, ge=0)
    performance_max_drawdown_pct: float = Field(default=0.15, ge=0, le=1)
    performance_min_excess_return_vs_btc: float = Field(default=0.0)
    performance_min_profit_factor: float = Field(default=1.0, ge=0)
    performance_missed_winner_threshold_pct: float = Field(default=0.02, ge=0)
    performance_avoided_loss_threshold_pct: float = Field(default=-0.02, le=0)
    performance_evaluation_flat_threshold_pct: float = Field(default=0.005, ge=0)
    readiness_min_audit_events: int = Field(default=5, ge=0)
    readiness_require_kill_switch_test: bool = True
    readiness_fresh_system_max_decisions: int = Field(default=5, ge=0)
    hosting_required_env_keys: str = "DATABASE_URL"

    @property
    def asset_whitelist_list(self) -> list[str]:
        return [item.strip() for item in self.asset_whitelist.split(",") if item.strip()]

    @property
    def stablecoin_symbols_list(self) -> list[str]:
        return [item.strip() for item in self.stablecoin_symbols.split(",") if item.strip()]

    @property
    def alpha_tier_1_markets_list(self) -> list[str]:
        return [item.strip() for item in self.alpha_tier_1_markets.split(",") if item.strip()]

    @property
    def alpha_tier_2_markets_list(self) -> list[str]:
        return [item.strip() for item in self.alpha_tier_2_markets.split(",") if item.strip()]

    @property
    def correlation_cluster_markets_list(self) -> list[str]:
        return [
            item.strip()
            for item in self.correlation_cluster_markets.split(",")
            if item.strip()
        ]

    @property
    def capital_promotion_tiers_list(self) -> list[int]:
        return [
            int(item.strip())
            for item in self.capital_promotion_tiers_eur.split(",")
            if item.strip()
        ]

    @property
    def idle_defensive_markets_list(self) -> list[str]:
        return [
            item.strip()
            for item in self.idle_defensive_markets.split(",")
            if item.strip()
        ]

    @property
    def macro_risk_off_impact_hints_list(self) -> list[str]:
        return [
            item.strip()
            for item in self.macro_risk_off_impact_hints.split(",")
            if item.strip()
        ]

    @property
    def hosting_required_env_keys_list(self) -> list[str]:
        return [
            item.strip().upper()
            for item in self.hosting_required_env_keys.split(",")
            if item.strip()
        ]


def get_settings() -> Settings:
    return Settings()
