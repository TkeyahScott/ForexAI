# ==========================================
# FOREXAI: BROKER CLOCK CONVERSION TESTS
# ==========================================

# The broker's clock is New York time plus 7 hours, so it follows
# United States daylight-saving dates. These tests check that
# candle times convert to UTC correctly all year, including the
# weeks where US and European clock changes disagree.
#
# MetaTrader 5 does not need to be running.
#
# Run from the project root with:
#   python -m data.tests.test_broker_clock_conversion

import unittest

import pandas as pd

from data.market_data import convert_broker_timestamps_to_utc


def broker_epoch(clock_text):
    """
    Unix timestamp for a broker clock reading.

    MT5 stores broker clock time as if it were UTC, so
    "2025-03-17 00:00" on the broker's clock becomes the number
    of seconds since 1970 to 2025-03-17 00:00 UTC.
    """

    return int(pd.Timestamp(clock_text, tz="UTC").timestamp())


def to_utc(clock_text):
    """Convert one broker clock reading into a UTC Timestamp."""

    return convert_broker_timestamps_to_utc(
        [broker_epoch(clock_text)]
    ).iloc[0]


# The Sundays where the forex week opened one hour "late" when
# European rules were used. On each one, US clocks and European
# clocks disagreed about summer time.
MISMATCH_SUNDAYS = [
    "2024-10-27",
    "2025-03-09", "2025-03-16", "2025-03-23",
    "2025-10-26",
    "2026-03-08", "2026-03-15", "2026-03-22",
    "2026-10-25"
]


class TestBrokerClockConversion(unittest.TestCase):

    def test_known_winter_timestamp(self):
        # Winter broker time is UTC+2.
        self.assertEqual(
            convert_broker_timestamps_to_utc([1794369600]).iloc[0],
            pd.Timestamp("2026-11-11 02:00:00", tz="UTC")
        )

    def test_winter_offset_is_two_hours(self):
        self.assertEqual(
            to_utc("2025-01-14 12:00"),
            pd.Timestamp("2025-01-14 10:00", tz="UTC")
        )

    def test_summer_offset_is_three_hours(self):
        self.assertEqual(
            to_utc("2025-07-08 12:00"),
            pd.Timestamp("2025-07-08 09:00", tz="UTC")
        )

    def test_result_is_utc_aware(self):
        result = convert_broker_timestamps_to_utc([1794369600]).iloc[0]

        self.assertEqual(str(result.tz), "UTC")

    def test_accepts_a_pandas_series(self):
        series = pd.Series([broker_epoch("2025-01-14 12:00")])

        result = convert_broker_timestamps_to_utc(series)

        self.assertEqual(len(result), 1)

    def test_mismatch_week_uses_the_us_rule(self):
        # 2025-03-17 12:00 on the broker clock. US summer time has
        # started (broker is UTC+3) but Europe's has not.
        self.assertEqual(
            to_utc("2025-03-17 12:00"),
            pd.Timestamp("2025-03-17 09:00", tz="UTC")
        )

        # Late October: Europe is back on winter time but the US
        # is not yet, so the broker is still UTC+3.
        self.assertEqual(
            to_utc("2025-10-28 12:00"),
            pd.Timestamp("2025-10-28 09:00", tz="UTC")
        )

    def test_week_after_the_us_change_goes_back_to_utc_plus_two(self):
        self.assertEqual(
            to_utc("2025-11-04 12:00"),
            pd.Timestamp("2025-11-04 10:00", tz="UTC")
        )

    def test_weekly_open_is_5pm_new_york_on_the_nine_problem_weekends(self):
        # The forex week opens Sunday 17:00 New York time, which is
        # Monday 00:00 on the broker's clock.
        for sunday in MISMATCH_SUNDAYS:

            monday = pd.Timestamp(sunday) + pd.Timedelta(days=1)

            opened = to_utc(f"{monday:%Y-%m-%d} 00:00")

            new_york = opened.tz_convert("America/New_York")

            self.assertEqual(
                new_york.hour, 17,
                f"Week opening {sunday} reads {new_york} in New York."
            )

            self.assertEqual(new_york.date().isoformat(), sunday)

    def test_weekly_open_is_5pm_new_york_every_week_for_two_years(self):
        sundays = pd.date_range("2024-10-20", "2026-12-06", freq="W-SUN")

        self.assertGreater(len(sundays), 100)

        for sunday in sundays:

            monday = sunday + pd.Timedelta(days=1)

            opened = to_utc(f"{monday:%Y-%m-%d} 00:00")

            self.assertEqual(
                opened.tz_convert("America/New_York").hour, 17,
                f"Week opening {sunday:%Y-%m-%d} is not 17:00 New York."
            )

    def test_hourly_candles_across_clock_change_weeks_stay_in_order(self):
        # A full trading week of hourly candles around each change.
        for monday in ("2024-10-28", "2024-11-04", "2025-03-10",
                       "2025-03-31", "2025-10-27", "2025-11-03"):

            clock = pd.date_range(
                start=f"{monday} 00:00", periods=120, freq="1h", tz="UTC"
            )

            epochs = [int(moment.timestamp()) for moment in clock]

            converted = convert_broker_timestamps_to_utc(epochs)

            self.assertEqual(len(converted), 120)
            self.assertTrue(converted.is_monotonic_increasing)
            self.assertTrue(converted.is_unique)

            # Every candle is exactly one hour after the one before it.
            self.assertTrue(
                (converted.diff().dropna() == pd.Timedelta(hours=1)).all()
            )


if __name__ == "__main__":
    unittest.main()