# ==========================================
# FOREXAI: BACKTEST PERIODS
# ==========================================

# Splits history into two parts:
#
#   DEVELOPMENT  everything before HOLDOUT_START. Try ideas here.
#   HOLDOUT      everything from HOLDOUT_START onward. Locked away.
#
# An idea only counts if it was chosen using the development
# period and THEN also works on the holdout. Each look at the
# holdout is recorded, because every extra look makes it a
# little less trustworthy.

from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from config import backtest_config as bcfg


MODES = ("dev", "holdout", "all")


def holdout_start():
    """The first moment of the locked-away period (UTC)."""

    return pd.Timestamp(bcfg.HOLDOUT_START, tz="UTC")


def resolve_period(mode):
    """
    Turn a mode into a (start, end) pair of UTC times.

    None means "no limit" on that side. The end is exclusive.
    """

    boundary = holdout_start()

    if mode == "dev":
        return None, boundary

    if mode == "holdout":
        return boundary, None

    if mode == "all":
        return None, None

    raise ValueError(
        f"Unknown period '{mode}'. Use one of: {', '.join(MODES)}."
    )


def describe_period(mode):
    """A short description for report headings."""

    boundary = f"{holdout_start():%Y-%m-%d}"

    if mode == "dev":
        return f"DEVELOPMENT period (before {boundary})"

    if mode == "holdout":
        return f"HOLDOUT period (from {boundary})"

    return "FULL history (development and holdout together)"


def uses_holdout(mode):
    """True if this mode shows results from the locked-away period."""

    return mode in ("holdout", "all")


def previous_holdout_looks():
    """How many times the holdout has already been opened."""

    path = Path(bcfg.HOLDOUT_LOG)

    if not path.exists():
        return 0

    with open(path, "r", encoding="utf-8") as file:
        return sum(1 for line in file if line.strip())


def confirm_holdout_access(mode, ask=input):
    """
    Ask before showing holdout results, and record the look.

    Args:
        mode: "holdout" or "all".
        ask: Function used to ask the question (replaced in tests).

    Returns:
        True if the user confirmed.
    """

    looks = previous_holdout_looks()

    print("\n==========================================")
    print("LOCKED TEST PERIOD")
    print("==========================================")
    print(
        f"You are about to look at the holdout period "
        f"(from {holdout_start():%Y-%m-%d})."
    )
    print(
        "It only means something if you have NOT adjusted the "
        "strategy after seeing it."
    )
    print(f"Times it has been opened before: {looks}")

    if looks > 0:
        print(
            "Each extra look makes it less trustworthy, because ideas "
            "start to get chosen to suit it."
        )

    answer = ask("\nType YES to continue: ")

    if answer.strip() != "YES":
        return False

    path = Path(bcfg.HOLDOUT_LOG)
    path.parent.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    with open(path, "a", encoding="utf-8") as file:
        file.write(f"{stamp}  mode={mode}\n")

    return True