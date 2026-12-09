# ForexAI

ForexAI KeyS Devs. Last updated 9 December 2026.

ForexAI is a Python project that connects to MetaTrader 5 (MT5), retrieves Forex market data, analyses it, and checks proposed trades against risk rules. It also contains a backtesting toolkit that was used to test a trading strategy honestly.

> **Read this first.** The first strategy built here, Strategy 1.0, **did not show a profitable edge** when backtested on about 18 months of data. Five other entry ideas were screened and **none passed**. ForexAI does not currently produce trading signals worth acting on. Do not use it with real money. It never places trades: it only reads data and reports.

## What ForexAI is today

The project began as a plan for a semi-automated trading assistant. Testing showed that the strategy at its centre does not beat chance, so the project now has two useful parts:

1. **A trade check.** You choose a pair and a direction. ForexAI runs 14 checks (data quality, spread, stop-loss, position size, margin, account-wide limits) and answers GO or NO-GO with the reason for every check. The decision stays with you.
2. **A backtesting toolkit.** It replays history through the same checks the live system uses, compares a strategy against random entries, and keeps a locked-away test period so results cannot be quietly tuned.

## Development status

### Completed

- Market data retrieval from MT5 for eight pairs across M15, H1 and H4, excluding the candle that is still forming.
- Broker-time to UTC conversion, with Trinidad and Tobago time for user-facing times.
- EMA20, EMA50, RSI14 and ATR14 indicators and a pipeline that adds them to each dataset.
- A data validator (duplicates, ordering, price integrity).
- **Strategy 1.0** (rules below) and an **evaluator** that applies 12 checks and returns BUY, SELL or NO TRADE with a reason code.
- Risk-based position sizing and margin checks using MT5's own calculations.
- **Backtester**, **random-entry baselines**, a **locked-away holdout period**, a **signal quality check**, a **spread diagnostic** and a pre-registered **idea screen**.
- **Account-wide limits** (open trades, currency exposure, total risk, daily loss).
- **Trade check**, which uses all of the above on a live pair.

### Not built

- A market scan table across all eight pairs.
- A browser dashboard. The tools run in the terminal.
- A watcher that warns about open trades with no stop-loss.
- Any order placement. This is deliberate.
- A strategy that has passed testing.

## What the testing found

All results below are from the **development period** (December 2024 to June 2026), using about 2.1 years of M15, H1 and H4 history from a MetaQuotes-Demo account.

| Test | Result |
|---|---|
| Strategy 1.0 backtest | 2,797 trades, 29.6% won, average **-0.14 R** per trade, profit factor 0.81 |
| Random direction entries (same stops and costs) | average -0.10 R |
| Trend-only entries at random times | average -0.12 R |
| Strategy vs random entries | **Not clearly different** |
| Signal quality | After a signal, price moved slightly *against* it over 1 to 8 hours |
| Idea screen (5 ideas, 4 time windows) | **None passed** a 3.5 standard-error bar after the spread |

R is the amount risked on a trade. A result of -0.14 R means the average trade lost 14% of what it risked.

What this means:

- With a 1.5 x ATR stop and a 2:1 target, a trade needs to win about one in three just to break even before costs. Random entries won about 31% and the strategy 29.6%.
- Changing stops, targets or sessions would only fit noise. The entry rule itself showed no usable edge.
- About 44% of Strategy 1.0 signals were rejected for a spread wider than 10% of the stop-loss. The spread filter is working, and it is not the cause of the losses.
- The holdout period (from 2026-06-08) has **not** been opened. Any future idea must be written down first, screened on the development period, and then looked at on the holdout once.

### Limits of the testing

- Only about 2.1 years of history is available from the demo account.
- Swap, slippage and margin are not modelled in the backtest. Commission is set to zero. Money results use today's tick values, so the R figures are more reliable.
- Results on different pairs move together, so the true uncertainty is larger than the standard errors shown.
- A demo account's spreads may differ from a live account's.

## Strategy 1.0 (as implemented)

- **H4 trend.** Bullish when EMA20 is above EMA50 and the close is above EMA20. Bearish is the mirror image.
- **H1 confirmation.** Bullish when EMA20 is above EMA50 and RSI14 is above 50. Bearish is the mirror image.
- **M15 entry.** For a BUY: H4 and H1 both bullish, the candle touches or dips below EMA20, closes back above it, is bullish, and RSI14 is above 50. A SELL is the mirror image.
- **Levels.** Stop-loss is 1.5 x the M15 ATR14. Take-profit is twice the stop distance.
- **Risk.** 1% of the account balance per trade.

The evaluator then applies these checks in order and stops at the first failure: data present and clean, timeframes aligned, market open, data fresh, London or New York session, optional trend strength, the signal, live price sanity (within 2 ATR of the last candle), spread (at most 10% of the stop), the broker's minimum stop distance, position size within the risk limit, and free margin.

## The trade check

With MT5 open and logged in to a demo account:

```
python -m dashboard.trade_check EURUSD BUY
```

It prints each check as PASS, FAIL, WARN or SKIPPED with a plain reason, then the plan (entry, stop-loss, take-profit, lots, money at risk, reward per 1 risk after the spread) and a verdict. A FAIL means NO-GO. A WARN (trading outside London and New York, or a trend that does not back your direction) is shown but does not block. The check never places an order.

A trade with no stop-loss has unknown risk, so the check assumes the normal 1% and shows a warning. It cannot stop you from moving or removing a stop after you enter a trade, because it only reads. Removing a stop-loss in the hope that price will come back is how small losses become large ones.

### Account-wide limits

Set in `config/risk_config.py`. They are risk choices, not facts, so change them to suit you.

| Limit | Default |
|---|---|
| Open trades at once | 3 |
| Trades leaning the same way on one currency | 2 |
| Total money at risk | 3% of the balance |
| Daily loss (including the risk of the new trade) | 3% of the balance |

BUY EURUSD is long EUR and short USD. SELL USDCHF is short USD and long CHF. Both are short the US dollar, so the currency limit counts them together. The forex day is measured from 17:00 New York time.

## What is verified and what is not

| Item | Status |
|---|---|
| Data retrieval, indicators and candle timestamps | Verified on a demo account. Every weekend's market open lands at 17:00 New York time. |
| Evaluator, position sizing and margin | Verified on a demo account, using pretend trades. |
| Trade check on live data | Verified on a demo account. |
| Balance and daily loss for closed trades | Verified: matched the account balance to the cent. |
| Risk of an open trade that has a stop-loss | **Not yet verified** against the terminal. |
| Daily limit resetting after 17:00 New York time | **Not yet verified.** |
| Any broker other than MetaQuotes-Demo | **Not verified.** |
| Any live account | **Not tested and not recommended.** |

## Initial Forex watchlist

EURUSD, USDJPY, GBPUSD, EURJPY, GBPJPY, AUDUSD, USDCAD and USDCHF. Broker symbol names can differ (for example with a suffix), so check the names in the connected terminal.

## Market data and timeframes

ForexAI retrieves completed candles for M15, H1 and H4, giving 24 datasets across the eight pairs. The forming candle is excluded. MT5 can return fewer candles than requested if the terminal has not downloaded enough history, and its local history for a pair can occasionally be out of date. The evaluator rejects stale or misaligned data instead of trading on it.

## Timezone handling

Broker time to UTC to Trinidad time (TT).

- **Broker time.** The MetaQuotes-Demo clock is **New York time plus 7 hours**. That is UTC+2 while the US is on standard time and UTC+3 while it is on daylight time, and it changes on **US** daylight-saving dates, not European ones. An earlier version of this project used European rules, which put candle times one hour off for about nine weeks in two years. This was found by checking that the forex week opens at 17:00 New York time and has been fixed.
- **UTC** is the internal standard for processing and indicators.
- **TT** is used for user-facing times. Trinidad and Tobago has no daylight saving.
- Run `python -m backtesting.download_history` and read its timestamp check before using a different broker: nearly every weekend should open at 17:00 New York time.

## Technology

- Python
- MetaTrader 5 Python integration
- pandas and NumPy

The project does not currently use a web framework, charting library or database. Streamlit, Matplotlib and SQLite were considered for a future dashboard but are not part of the project.

## Project structure

```
ForexAI/
├── analysis/            indicators, the indicator pipeline and the Strategy 1.0 analyzer
├── backtesting/         history download, replay engine, baselines, idea screen, holdout guard
├── config/              strategy_config.py, backtest_config.py, risk_config.py
├── dashboard/           the trade check
├── data/                market data retrieval, validation and timestamp conversion
├── risk_management/     position sizing, account-wide limits, daily loss arithmetic
├── trading_engine/      MT5 connection, the evaluator and the live test scripts
├── .gitignore
├── main.py
├── README.md
└── requirements.txt
```

Each folder has a `tests/` subfolder or test files beside the code. Look inside the folders for the full list of files.

## Configuration

All tunable numbers are in `config/`:

- `strategy_config.py` has the ATR stop multiplier, reward ratio, risk per trade, spread limit, price-sanity limit, sessions and margin use.
- `risk_config.py` has the account-wide limits.
- `backtest_config.py` has the history length, starting balance, commission and the holdout date.

**Do not change strategy settings after looking at backtest results** to make them look better on the same data. That makes the results less trustworthy, not more.

## Requirements

- Windows (the current development environment)
- Python
- The MetaTrader 5 desktop terminal, running and signed in to a **demo** account
- A code editor such as VS Code (recommended)

## Setup

1. Get the project folder (`git clone` the repository URL, or open the folder you already have).
2. Create and activate a virtual environment from the project root in PowerShell:

   ```
   python -m venv .venv
   Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned
   .\.venv\Scripts\Activate.ps1
   ```

3. Install the dependencies:

   ```
   python -m pip install --upgrade pip
   python -m pip install -r requirements.txt
   ```

   If `requirements.txt` is empty, install the three packages the project needs: `python -m pip install MetaTrader5 pandas numpy`.
4. Open MT5 and sign in to the demo account. Keep it running for the live tests.

## Running the tests

Run from the project root with the virtual environment activated. Tests marked **live** need MT5 running and only read data.

Unit tests (no MT5 needed):

```
python -m analysis.tests.test_technical_indicators
python -m analysis.tests.test_indicator_pipeline
python -m data.tests.test_broker_clock_conversion
python -m trading_engine.tests.test_trade_evaluator
python -m trading_engine.tests.test_trade_split
python -m risk_management.tests.test_portfolio_rules
python -m risk_management.tests.test_account_state
python -m dashboard.tests.test_trade_check
python -m backtesting.tests.test_backtester
python -m backtesting.tests.test_signal_quality
python -m backtesting.tests.test_ideas
```

Live tests (read-only):

```
python -m analysis.tests.test_indicator_integration
python -m data.tests.test_market_configuration
python -m trading_engine.tests.test_live_data_timing
python -m trading_engine.tests.test_live_trade_evaluation
python -m trading_engine.tests.test_live_whatif_sizing
python -m dashboard.tests.test_live_account_state
```

## Running the backtests

```
python -m backtesting.download_history      # saves history and prints a coverage and timestamp report
python -m backtesting.run_backtest          # development period
python -m backtesting.run_baseline          # strategy against random entries
python -m backtesting.signal_quality        # does price move the way the signal says?
python -m backtesting.diagnose_spreads      # why signals are rejected for spread
python -m backtesting.idea_screen           # the pre-registered Strategy 2 ideas
```

These default to the **development period**. Adding `holdout` opens the locked-away period. It asks you to type YES and records every look in `backtesting/results/holdout_access.log`, because each extra look makes the holdout less trustworthy. Downloaded history and results are large and re-creatable, so they are not committed.

## Safety and development principles

- Use a demo account only. Do not connect this project to a live account.
- ForexAI never places orders. It reads data and reports.
- A proposed trade must not bypass the risk checks.
- Keep the stop-loss you planned. Do not move or remove it after entering a trade.
- A strategy needs to survive costs, a baseline comparison and a single look at unseen data before any real use.
- Results from a backtest or a demo account do not guarantee future performance.
- An AI language model may help explain results but must not invent signals or override the risk controls.

## Version control

The project uses Git on the `main` branch.

```
git status
git add <files>
git commit -m "Describe your changes"
git log -1 --oneline
```

`.gitignore` excludes the virtual environment, Python caches, environment files and the downloaded backtest data. Do not commit passwords, API keys, account details or other secrets.

## Disclaimer

Forex trading involves substantial risk of loss and is not suitable for everyone. ForexAI is an educational software project. It is not financial advice and does not guarantee any return. The testing in this repository found no profitable strategy. Do not trade real money based on it.