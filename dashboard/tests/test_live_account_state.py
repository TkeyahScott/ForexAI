# ==========================================
# FOREXAI: LIVE ACCOUNT STATE TEST
# ==========================================

# Reads your balance, open trades and today's loss from MetaTrader 5
# and prints them, so you can compare them with the terminal.
#
# This test is READ-ONLY. It never places trades.
#
# MT5 must be open and logged in to your demo account.
#
# Run it from the project root with:
#   python -m dashboard.tests.test_live_account_state
#
# To see open trades and a non-zero loss, open one or two small
# trades on the DEMO account first, with and without a stop-loss.

import pandas as pd

from config import risk_config as rcfg
from data.market_data import convert_utc_to_trinidad_time
from risk_management.account_state import forex_day_start
from trading_engine.trade_evaluator import MT5Broker


def test_live_account_state():

    print("\nStarting ForexAI live account state test...")
    print("This test is read-only. It never places trades.")

    now = pd.Timestamp.now(tz="UTC")

    day_start = forex_day_start(now)

    with MT5Broker() as broker:

        balance = broker.account_balance()
        positions = broker.open_positions()
        daily_loss = broker.daily_loss(now)

    # --------------------------------------
    # Report
    # --------------------------------------

    print("\n==========================================")
    print("ACCOUNT STATE")
    print("==========================================")

    print(f"Balance: {balance}")

    print(f"\nThe current forex day began at:")
    print(f"  {day_start:%Y-%m-%d %H:%M} UTC")

    trinidad = convert_utc_to_trinidad_time(pd.Series([day_start])).iloc[0]

    print(f"  {trinidad:%Y-%m-%d %H:%M} Trinidad time")

    print(f"\nOpen trades: {len(positions)}")

    total_risk = 0.0

    for position in positions:

        note = (
            "  (no stop-loss, risk assumed)"
            if position["assumed_risk"] else ""
        )

        print(
            f"  {position['symbol']:<8}{position['direction']:<6}"
            f"risk {position['risk_money']:>8.2f}{note}"
        )

        total_risk += position["risk_money"]

    print(f"\nTotal money at risk: {total_risk:.2f}")
    print(f"Lost so far today (closed and open trades): {daily_loss:.2f}")

    if balance:

        print(
            f"\nTotal risk limit: "
            f"{balance * rcfg.MAX_TOTAL_RISK_PERCENT / 100:.2f} "
            f"({rcfg.MAX_TOTAL_RISK_PERCENT}% of the balance)"
        )
        print(
            f"Daily loss limit: "
            f"{balance * rcfg.MAX_DAILY_LOSS_PERCENT / 100:.2f} "
            f"({rcfg.MAX_DAILY_LOSS_PERCENT}% of the balance)"
        )

    # --------------------------------------
    # Sanity checks
    # --------------------------------------

    if balance is None or balance <= 0:
        raise AssertionError("The balance could not be read.")

    for position in positions:

        if position["risk_money"] < 0:
            raise AssertionError(
                f"{position['symbol']} has a negative risk."
            )

    if daily_loss < 0:
        raise AssertionError("Today's loss cannot be negative.")

    print("\n==========================================")
    print("HOW TO CHECK THESE NUMBERS")
    print("==========================================")
    print("1. Balance: compare with the Balance line in the MT5 Trade tab.")
    print("2. Open trades: compare the list with the Trade tab. Each")
    print("   risk should equal the loss shown if its stop-loss is hit.")
    print("3. Lost today: in the MT5 History tab, add up Profit, Swap and")
    print("   Commission for deals since the time shown above, then add the")
    print("   Profit column of open trades. A loss should match this number.")
    print("   Deposits and withdrawals must not be included.")

    print("\nLIVE ACCOUNT STATE TEST COMPLETED.")


if __name__ == "__main__":

    try:
        test_live_account_state()

    except Exception as error:

        print("\nLIVE ACCOUNT STATE TEST FAILED.")
        print(f"Reason: {error}")

        # Preserve the error details for troubleshooting.
        raise