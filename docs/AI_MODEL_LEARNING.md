# DHANVIX AI Model — how it learns (plain language)

This is the document to read before an interview. If you can explain
this page, you can explain the AI part of DHANVIX honestly.

## The loop, in one paragraph

Every day DHANVIX paper-trades in the live market. Each paper trade
and frozen signal is stored as an **experience**: what all 11 agents
were saying at decision time, what action was taken (long/short/wait),
the frozen entry/stop/target, and what actually happened. Profit
earns **points** (+100 per +1R, net of charges), loss loses points.
After market close the model **retrains** on all experiences. Next
day it publishes its own **AI Top 3** in the AI Model tab — separate
from the main Top Picks — and those predictions get scored against
reality in a **day-by-day accuracy ledger**.

## Why daily training, not every second

Experiences are recorded continuously as trades resolve. The model
updates once a day. Retraining every second would chase noise: one
trade closing would swing the weights, and the model would memorise
the last few minutes. Daily batch training on a growing experience
store is standard practice and cheap to run.

## Why points scale with R

Flat +100 for any profit and −100 for any loss teaches the model
that a tiny win equals a big win. Points = 100 × net R (capped at
±350) means a +2.15R target hit earns +215, a full stop-loss earns
−100, and a trade that only looked profitable before charges earns
almost nothing. The model learns to prefer trades that make money
*after costs* — which is the whole lesson of December's charges.

## The learner (and why this one)

- **Contextual bandit / online logistic regression** over agent
  scores (`core/ai_learning.py`). Each agent is one feature. Agents
  whose view preceded profitable trades gain weight; agents linked
  to losses lose weight. Explainable, works on hundreds of
  experiences, no GPU needed.
- **Double DQN** (`core/rl/`) already existed. It keeps training in
  shadow on the same experiences. It was previously REJECTED by its
  own promotion gates — correctly. It earns influence only by
  passing the same gates as everything else.
- **Calibration check**: if the model says 60% and wins 40%, the
  ledger shows the gap and gates stay closed.
- **Walk-forward honesty**: the last 20% of experiences are held out
  of training to measure accuracy the model did not memorise.

A bigger network now would just memorise a few hundred experiences.
Best model = best measured expectancy after charges out-of-sample,
not most complex model.

## Promotion gates (why it cannot hurt you yet)

The AI Top 3 is EXPERIMENTAL/SHADOW, paper only. It does not touch
the main Top Picks and never places orders. It earns influence only
after: ≥100 resolved predictions, expectancy > 0 after charges, and
small calibration error. Trading stays manual, always.

## Data

yfinance now (delayed, limited intraday history). Groww Pro API
later, after profit, for live quotes/depth/circuit limits and 1-minute
candles. The experience store is data-source agnostic: better data
later makes the same loop learn faster, no rewrite needed.
