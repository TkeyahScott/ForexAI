# ==========================================
# FOREXAI: TRADE CHECK TESTS
# ==========================================

# Tests the trade check with made-up candles and a fake broker, so
# MetaTrader 5 does not need to be running.
#
# Run from the project root with:
#   python -m dashboard.tests.test_trade_check

import unittest

from dashboard.trade_check import (
    ALL_GATES,
    FAIL,
    PASS,
    SKIPPED,
    WARN,
    check_trade,
    failing_entry_gate,
    format_report
)
from trading_engine.tests.test_trade_evaluator import (
    NOW,
    FakeBroker,
    make_data
)


class AccountBroker(FakeBroker):
    """The fake broker plus the account details the check reads."""

    def __init__(self, balance=3000.0, positions=None, daily=0.0, **kwargs):
        super().__init__(**kwargs)
        self.balance = balance
        self.positions = positions or []
        self.daily = daily

    def account_balance(self):
        return self.balance

    def open_positions(self):
        return list(self.positions)

    def daily_loss(self, now=None):
        return self.daily


def position(symbol, direction, risk=10.0, **extra):
    return {
        "symbol": symbol, "direction": direction,
        "risk_money": risk, **extra
    }


def run(direction="BUY", data=None, broker=None, now=NOW):
    return check_trade(
        "EURUSD",
        direction,
        data if data is not None else make_data(),
        broker if broker is not None else AccountBroker(),
        now
    )


def status(result, name):
    return next(g for g in result["gates"] if g["name"] == name)["status"]


# ==========================================
# A TRADE THAT PASSES
# ==========================================

class TestGoodTrade(unittest.TestCase):

    def test_every_check_passes(self):
        result = run()

        self.assertEqual(result["verdict"], "GO")

        for gate in result["gates"]:
            self.assertEqual(gate["status"], PASS, gate)

    def test_every_check_is_listed_in_order(self):
        result = run()

        self.assertEqual([g["name"] for g in result["gates"]], ALL_GATES)

        self.assertTrue(all(g["message"] for g in result["gates"]))

    def test_plan_size_and_account_are_reported(self):
        result = run()

        self.assertEqual(result["plan"]["direction"], "BUY")
        self.assertEqual(result["sizing"]["position_size"], 0.5)
        self.assertEqual(result["account"]["balance"], 3000.0)
        self.assertEqual(result["account"]["open_trades"], 0)
        self.assertEqual(result["reasons"], [])

    def test_lower_case_direction_is_accepted(self):
        self.assertEqual(run("buy")["verdict"], "GO")

    def test_bad_direction_is_refused(self):
        with self.assertRaises(ValueError):
            run("HOLD")


# ==========================================
# WARNINGS DO NOT BLOCK
# ==========================================

class TestWarnings(unittest.TestCase):

    def test_trading_against_the_trend_warns(self):
        # The made-up market is bullish, so a SELL goes against it.
        result = run("SELL")

        self.assertEqual(status(result, "Trend"), WARN)
        self.assertEqual(result["verdict"], "GO")
        self.assertEqual(result["trend"]["h4_trend"], "BULLISH")

        message = next(
            g for g in result["gates"] if g["name"] == "Trend"
        )["message"]

        self.assertIn("against the trend", message)

    def test_a_mixed_trend_warns_differently(self):
        data = make_data()
        data["H1"]["rsi_14"] = 45.0   # H1 no longer confirms

        result = run("BUY", data=data)

        message = next(
            g for g in result["gates"] if g["name"] == "Trend"
        )["message"]

        self.assertEqual(status(result, "Trend"), WARN)
        self.assertIn("does not clearly back", message)
        self.assertEqual(result["verdict"], "GO")

    def test_outside_the_sessions_warns(self):
        data = make_data(m15_close="2026-03-10 03:00")

        result = run(data=data, now="2026-03-10 03:02")

        self.assertEqual(status(result, "Trading session"), WARN)
        self.assertEqual(result["verdict"], "GO")

    def test_open_trades_without_a_stop_warn(self):
        broker = AccountBroker(positions=[
            position("GBPJPY", "SELL", 30.0, assumed_risk=True)
        ])

        result = run(broker=broker)

        self.assertEqual(status(result, "Account state"), WARN)
        self.assertIn("no stop-loss", next(
            g for g in result["gates"] if g["name"] == "Account state"
        )["message"])
        self.assertEqual(result["verdict"], "GO")


# ==========================================
# DATA PROBLEMS STOP EVERYTHING
# ==========================================

class TestDataProblems(unittest.TestCase):

    def test_old_data_blocks_the_trade(self):
        result = run(now="2026-03-10 16:30")

        self.assertEqual(result["verdict"], "NO-GO")
        self.assertEqual(status(result, "Market data"), FAIL)
        self.assertIn("STALE_DATA", result["reasons"])

        # Nothing else can be trusted, so nothing else is checked.
        for gate in result["gates"][1:]:
            self.assertEqual(gate["status"], SKIPPED)

    def test_missing_data_blocks_the_trade(self):
        result = run(data={"H4": None, "H1": None, "M15": None})

        self.assertEqual(result["verdict"], "NO-GO")
        self.assertEqual(status(result, "Market data"), FAIL)

    def test_no_data_at_all_blocks_the_trade(self):
        result = check_trade("EURUSD", "BUY", None, AccountBroker(), NOW)

        self.assertEqual(result["verdict"], "NO-GO")


# ==========================================
# THE ENTRY CHECKS
# ==========================================

class TestEntryChecks(unittest.TestCase):

    def test_wide_spread_blocks_and_later_checks_wait(self):
        broker = AccountBroker(bid=1.1048, ask=1.1050)

        result = run(broker=broker)

        self.assertEqual(result["verdict"], "NO-GO")
        self.assertEqual(status(result, "Spread"), FAIL)
        self.assertIn("SPREAD_TOO_WIDE", result["reasons"])

        # Earlier checks passed. Later ones were not reached.
        self.assertEqual(status(result, "Live price"), PASS)
        self.assertEqual(status(result, "Price sanity"), PASS)
        self.assertEqual(status(result, "Position size"), SKIPPED)
        self.assertEqual(status(result, "Margin"), SKIPPED)
        self.assertEqual(status(result, "Open trades"), SKIPPED)

    def test_far_off_price_blocks(self):
        broker = AccountBroker(bid=1.1100, ask=1.11002)

        result = run(broker=broker)

        self.assertEqual(status(result, "Price sanity"), FAIL)
        self.assertIn("PRICE_JUMP", result["reasons"])

    def test_no_live_price_blocks(self):
        result = run(broker=AccountBroker(no_tick=True))

        self.assertEqual(status(result, "Live price"), FAIL)

    def test_close_stop_blocks(self):
        result = run(broker=AccountBroker(stops_level=100))

        self.assertEqual(status(result, "Broker minimum"), FAIL)

    def test_risk_limit_blocks_before_margin(self):
        error = ValueError(
            "Projected trade loss exceeds the permitted risk amount."
        )

        result = run(broker=AccountBroker(size_error=error))

        self.assertEqual(status(result, "Position size"), FAIL)
        self.assertEqual(status(result, "Margin"), SKIPPED)

        # No size means no known risk, so the account limits wait.
        self.assertEqual(status(result, "Open trades"), SKIPPED)

    def test_margin_blocks_but_account_limits_still_run(self):
        result = run(broker=AccountBroker(margin=900.0, free=1000.0))

        self.assertEqual(status(result, "Margin"), FAIL)
        self.assertEqual(status(result, "Position size"), PASS)
        self.assertEqual(status(result, "Open trades"), PASS)
        self.assertEqual(result["verdict"], "NO-GO")


class TestFailingEntryGate(unittest.TestCase):

    def test_data_errors_are_placed_by_how_far_the_check_got(self):
        base = {"reasons": ["DATA_UNAVAILABLE"]}

        self.assertEqual(failing_entry_gate(base), "Live price")

        self.assertEqual(
            failing_entry_gate({**base, "plan": {"x": 1}}), "Position size"
        )

        self.assertEqual(
            failing_entry_gate(
                {**base, "plan": {"x": 1}, "sizing": {"y": 1}}
            ),
            "Margin"
        )

    def test_known_reasons_map_to_their_checks(self):
        self.assertEqual(
            failing_entry_gate({"reasons": ["SPREAD_TOO_WIDE"]}), "Spread"
        )
        self.assertEqual(
            failing_entry_gate({"reasons": ["BELOW_MIN_VOLUME"]}),
            "Position size"
        )


# ==========================================
# ACCOUNT-WIDE LIMITS
# ==========================================

class TestAccountLimits(unittest.TestCase):

    def test_too_many_open_trades(self):
        broker = AccountBroker(positions=[
            position("GBPJPY", "SELL"),
            position("AUDCAD", "BUY"),
            position("NZDCHF", "BUY")
        ])

        result = run(broker=broker)

        self.assertEqual(status(result, "Open trades"), FAIL)
        self.assertEqual(result["verdict"], "NO-GO")
        self.assertIn("MAX_OPEN_TRADES", result["reasons"])

    def test_too_many_trades_short_the_same_currency(self):
        # BUY EURUSD is short USD. Two trades are already short USD.
        broker = AccountBroker(positions=[
            position("GBPUSD", "BUY"),
            position("AUDUSD", "BUY")
        ])

        result = run(broker=broker)

        self.assertEqual(status(result, "Currency risk"), FAIL)
        self.assertEqual(status(result, "Open trades"), PASS)

    def test_total_risk_over_the_limit(self):
        # The limit is 90 on a 3000 balance. 85 is open, plus 9.5 new.
        broker = AccountBroker(positions=[position("GBPJPY", "SELL", 85.0)])

        result = run(broker=broker)

        self.assertEqual(status(result, "Total risk"), FAIL)

    def test_daily_loss_limit(self):
        # 85 lost today leaves 5 of room, and this trade risks 9.5.
        result = run(broker=AccountBroker(daily=85.0))

        self.assertEqual(status(result, "Daily loss"), FAIL)
        self.assertEqual(result["verdict"], "NO-GO")

    def test_account_that_cannot_be_read_blocks(self):
        result = run(broker=AccountBroker(balance=None))

        self.assertEqual(status(result, "Account state"), FAIL)
        self.assertEqual(result["verdict"], "NO-GO")
        self.assertEqual(status(result, "Open trades"), SKIPPED)

    def test_an_error_reading_positions_blocks(self):
        class BrokenBroker(AccountBroker):
            def open_positions(self):
                raise RuntimeError("terminal not connected")

        result = run(broker=BrokenBroker())

        self.assertEqual(status(result, "Account state"), FAIL)
        self.assertIn("terminal not connected", next(
            g for g in result["gates"] if g["name"] == "Account state"
        )["message"])


# ==========================================
# THE REPORT
# ==========================================

class TestReport(unittest.TestCase):

    def test_a_go_report(self):
        text = format_report(run())

        self.assertIn("TRADE CHECK: BUY EURUSD", text)
        self.assertIn("Verdict: GO", text)
        self.assertIn("Trade plan:", text)
        self.assertIn("No order has been placed", text)

    def test_a_no_go_report_names_the_first_problem(self):
        text = format_report(run(broker=AccountBroker(bid=1.1048, ask=1.1050)))

        self.assertIn("Verdict: NO-GO", text)
        self.assertIn("Do not take this trade", text)
        self.assertIn("First problem: Spread", text)

    def test_warnings_are_mentioned(self):
        text = format_report(run("SELL"))

        self.assertIn("warning(s)", text)

    def test_every_check_appears(self):
        text = format_report(run())

        for name in ALL_GATES:
            self.assertIn(name, text)


if __name__ == "__main__":
    unittest.main()