"""DHANVIX Reinforcement Learning Research & Shadow Intelligence Engine (NSE/BSE Cash Equity ONLY)."""

from core.rl.environment import CashEquityTradingEnv, split_chronological_slices
from core.rl.intelligence import (
    KnowledgeBaseManager,
    MistakeAnalysisEngine,
    build_what_dhanvix_learned_today,
    compute_strategy_regime_matrix,
    run_daily_learning_intelligence_pipeline,
)
from core.rl.observation import (
    MARKET_FEATURE_NAMES,
    OBSERVATION_DIM,
    OBSERVATION_FEATURE_NAMES,
    OBSERVATION_SCHEMA_VERSION,
    RLObservation,
    build_market_observation,
)
from core.rl.policy import (
    ACTION_COUNT,
    ACTION_NAMES,
    DoubleDQNPolicy,
    NoTradeBaselinePolicy,
    RLAction,
    RuleStrategyBaselinePolicy,
    legal_action_indices,
    legal_action_mask,
)
from core.rl.reward import RewardBreakdown, RewardConfig, compute_trade_reward
from core.rl.shadow import RLShadowEngine
from core.rl.trainer import (
    evaluate_policy_on_env,
    evaluate_promotion_gates,
    train_and_evaluate_rl_candidate,
)

__all__ = [
    "ACTION_COUNT",
    "ACTION_NAMES",
    "CashEquityTradingEnv",
    "DoubleDQNPolicy",
    "KnowledgeBaseManager",
    "MARKET_FEATURE_NAMES",
    "MistakeAnalysisEngine",
    "NoTradeBaselinePolicy",
    "OBSERVATION_DIM",
    "OBSERVATION_FEATURE_NAMES",
    "OBSERVATION_SCHEMA_VERSION",
    "RLAction",
    "RLObservation",
    "RLShadowEngine",
    "RewardBreakdown",
    "RewardConfig",
    "RuleStrategyBaselinePolicy",
    "build_market_observation",
    "build_what_dhanvix_learned_today",
    "compute_strategy_regime_matrix",
    "compute_trade_reward",
    "evaluate_policy_on_env",
    "evaluate_promotion_gates",
    "legal_action_indices",
    "legal_action_mask",
    "run_daily_learning_intelligence_pipeline",
    "split_chronological_slices",
    "train_and_evaluate_rl_candidate",
]
