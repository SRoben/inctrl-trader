"""Evaluate paper trading decisions and classify signal outcomes."""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.market_data import get_latest_snapshots
from app.models import (
    ExecutionResult,
    PaperTrade,
    SignalOutcomeEvaluation,
    TradingDecision,
)

OUTCOMES = frozenset({
    "open",
    "win",
    "loss",
    "missed_winner",
    "avoided_loss",
    "neutral",
})

IDLE_BLOCK_REASONS = frozenset({
    "data_quality_global_block",
    "benchmark_btc_invalid",
    "benchmark_eth_invalid",
    "too_many_market_failures",
    "exchange_unhealthy",
    "drawdown_block_new_entries",
    "macro_risk_off",
    "kill_switch",
    "global_kill_switch",
})


@dataclass(frozen=True)
class SignalOutcomeRecord:
    decision_id: str
    market: str | None
    strategy_source: str
    signal_timestamp: datetime
    entry_price: Decimal | None
    current_price: Decimal | None
    max_runup_pct: Decimal | None
    max_drawdown_pct: Decimal | None
    outcome: str
    holding_duration_seconds: int | None
    evaluation_timestamp: datetime
    explanation: str
    metrics_json: dict


class SignalOutcomeEvaluator:
    """Track and classify outcomes for each trading decision."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    async def evaluate_all(self, *, persist: bool = True) -> list[SignalOutcomeRecord]:
        decisions = list(
            (
                await self._session.execute(
                    select(TradingDecision).order_by(TradingDecision.created_utc.asc())
                )
            ).scalars()
        )
        trades_by_decision = await self._trades_by_decision()
        execution_by_decision = await self._executions_by_decision()
        snapshots = await get_latest_snapshots(self._session)
        mark_prices = {m: s.last for m, s in snapshots.items()}
        signal_prices = self._signal_reference_prices(decisions, snapshots)

        now = datetime.now(UTC)
        records: list[SignalOutcomeRecord] = []
        for decision in decisions:
            record = self._evaluate_one(
                decision,
                trade=trades_by_decision.get(decision.decision_id),
                execution=execution_by_decision.get(decision.decision_id),
                mark_prices=mark_prices,
                signal_price=signal_prices.get(decision.decision_id),
                now=now,
            )
            records.append(record)
            if persist:
                await self._upsert(record)
        if persist:
            await self._session.flush()
        return records

    def _evaluate_one(
        self,
        decision: TradingDecision,
        *,
        trade: PaperTrade | None,
        execution: ExecutionResult | None,
        mark_prices: dict[str, Decimal],
        signal_price: Decimal | None,
        now: datetime,
    ) -> SignalOutcomeRecord:
        market = decision.market or (trade.market if trade else None)
        current_price = mark_prices.get(market) if market else None
        signal_ts = decision.created_utc
        holding_seconds = int((now - signal_ts).total_seconds()) if signal_ts else None

        if trade is not None:
            entry = trade.price
            current = current_price or entry
            move_pct = self._pct_change(entry, current)
            runup = max(move_pct, Decimal("0"))
            drawdown = min(move_pct, Decimal("0"))

            if trade.side == "sell":
                outcome, explanation = self._sell_outcome(trade, execution)
            else:
                outcome, explanation = self._buy_outcome(move_pct, trade)
            return SignalOutcomeRecord(
                decision_id=decision.decision_id,
                market=market,
                strategy_source=decision.strategy_name,
                signal_timestamp=signal_ts,
                entry_price=entry,
                current_price=current,
                max_runup_pct=runup,
                max_drawdown_pct=drawdown,
                outcome=outcome,
                holding_duration_seconds=holding_seconds,
                evaluation_timestamp=now,
                explanation=explanation,
                metrics_json={
                    "execution_status": execution.status if execution else None,
                    "trade_side": trade.side,
                    "move_pct": str(move_pct),
                },
            )

        return self._idle_outcome(
            decision,
            market=market,
            signal_price=signal_price,
            current_price=current_price,
            holding_seconds=holding_seconds,
            now=now,
        )

    def _buy_outcome(self, move_pct: Decimal, trade: PaperTrade) -> tuple[str, str]:
        flat = Decimal(str(self._settings.performance_evaluation_flat_threshold_pct))
        if move_pct > flat:
            return "open", f"Buy {trade.market} open; mark-to-market +{move_pct:.2%}."
        if move_pct < -flat:
            return "open", f"Buy {trade.market} open; mark-to-market {move_pct:.2%}."
        return "open", f"Buy {trade.market} open; flat vs entry."

    def _sell_outcome(
        self,
        trade: PaperTrade,
        execution: ExecutionResult | None,
    ) -> tuple[str, str]:
        if execution and execution.status == "filled":
            return "win", f"Sell {trade.market} filled at {trade.price}."
        if execution and execution.status in {"rejected", "idle"}:
            return "neutral", f"Sell {trade.market} not completed ({execution.status})."
        return "win", f"Sell {trade.market} executed at {trade.price}."

    def _idle_outcome(
        self,
        decision: TradingDecision,
        *,
        market: str | None,
        signal_price: Decimal | None,
        current_price: Decimal | None,
        holding_seconds: int | None,
        now: datetime,
    ) -> SignalOutcomeRecord:
        reason = decision.reason
        missed_thr = Decimal(str(self._settings.performance_missed_winner_threshold_pct))
        avoided_thr = Decimal(str(self._settings.performance_avoided_loss_threshold_pct))
        flat = Decimal(str(self._settings.performance_evaluation_flat_threshold_pct))

        move_pct: Decimal | None = None
        if signal_price and current_price and signal_price > 0:
            move_pct = (current_price - signal_price) / signal_price

        if move_pct is not None:
            if move_pct >= missed_thr:
                outcome = "missed_winner"
                explanation = (
                    f"No trade; market {market} rose {move_pct:.2%} since signal — missed winner."
                )
            elif move_pct <= avoided_thr:
                outcome = "avoided_loss"
                explanation = (
                    f"No trade; market {market} fell {move_pct:.2%} — loss avoided ({reason})."
                )
            elif abs(move_pct) <= flat:
                outcome = "neutral"
                explanation = f"No trade; flat price action ({reason})."
            elif reason in IDLE_BLOCK_REASONS or "block" in reason or "idle" in reason:
                outcome = "avoided_loss"
                explanation = f"Intentional idle ({reason}); price move {move_pct:.2%}."
            else:
                outcome = "neutral"
                explanation = f"No trade ({reason}); price move {move_pct:.2%}."
        elif reason in IDLE_BLOCK_REASONS:
            outcome = "avoided_loss"
            explanation = f"Intentional risk idle: {reason}."
        else:
            outcome = "neutral"
            explanation = f"No trade recorded ({reason})."

        return SignalOutcomeRecord(
            decision_id=decision.decision_id,
            market=market,
            strategy_source=decision.strategy_name,
            signal_timestamp=decision.created_utc,
            entry_price=None,
            current_price=current_price,
            max_runup_pct=move_pct if move_pct and move_pct > 0 else None,
            max_drawdown_pct=move_pct if move_pct and move_pct < 0 else None,
            outcome=outcome,
            holding_duration_seconds=holding_seconds,
            evaluation_timestamp=now,
            explanation=explanation,
            metrics_json={"reason": reason, "move_pct": str(move_pct) if move_pct else None},
        )

    async def _upsert(self, record: SignalOutcomeRecord) -> None:
        existing = await self._session.scalar(
            select(SignalOutcomeEvaluation).where(
                SignalOutcomeEvaluation.decision_id == record.decision_id
            )
        )
        if existing:
            existing.market = record.market
            existing.strategy_source = record.strategy_source
            existing.signal_timestamp = record.signal_timestamp
            existing.entry_price = record.entry_price
            existing.current_price = record.current_price
            existing.max_runup_pct = record.max_runup_pct
            existing.max_drawdown_pct = record.max_drawdown_pct
            existing.outcome = record.outcome
            existing.holding_duration_seconds = record.holding_duration_seconds
            existing.evaluation_timestamp = record.evaluation_timestamp
            existing.explanation = record.explanation
            existing.metrics_json = record.metrics_json
        else:
            self._session.add(
                SignalOutcomeEvaluation(
                    decision_id=record.decision_id,
                    market=record.market,
                    strategy_source=record.strategy_source,
                    signal_timestamp=record.signal_timestamp,
                    entry_price=record.entry_price,
                    current_price=record.current_price,
                    max_runup_pct=record.max_runup_pct,
                    max_drawdown_pct=record.max_drawdown_pct,
                    outcome=record.outcome,
                    holding_duration_seconds=record.holding_duration_seconds,
                    evaluation_timestamp=record.evaluation_timestamp,
                    explanation=record.explanation,
                    metrics_json=record.metrics_json,
                )
            )

    async def _trades_by_decision(self) -> dict[str, PaperTrade]:
        rows = await self._session.execute(select(PaperTrade))
        return {row.decision_id: row for row in rows.scalars()}

    async def _executions_by_decision(self) -> dict[str, ExecutionResult]:
        rows = await self._session.execute(select(ExecutionResult))
        return {row.decision_id: row for row in rows.scalars()}

    @staticmethod
    def _signal_reference_prices(
        decisions: list[TradingDecision],
        snapshots: dict,
    ) -> dict[str, Decimal]:
        prices: dict[str, Decimal] = {}
        for decision in decisions:
            market = decision.market
            if not market:
                continue
            ctx = decision.context_json or {}
            if "mark_price" in ctx:
                prices[decision.decision_id] = Decimal(str(ctx["mark_price"]))
            elif market in snapshots:
                prices[decision.decision_id] = snapshots[market].last
        return prices

    @staticmethod
    def _pct_change(entry: Decimal, current: Decimal) -> Decimal:
        if entry <= 0:
            return Decimal("0")
        return (current - entry) / entry
