"""Rule of variant 12: > 65 %RH for 5 min turns the dehumidifier on, < 55 %RH turns it off."""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from policy import TURN_OFF, TURN_ON, PolicyState, advance  # noqa: E402

START = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
PERIOD = timedelta(seconds=10)


def feed(values, state=PolicyState(), start=START, period=PERIOD):
    """Feeds readings 10 s apart; returns the final state and (index, action) for every action."""
    actions = []
    for index, value in enumerate(values):
        state, action = advance(state, start + index * period, value)
        if action:
            actions.append((index, action))
    return state, actions


class PolicyTest(unittest.TestCase):
    def test_turns_on_once_after_five_minutes_above_65(self):
        # 31 readings 10 s apart span exactly 300 s: the 31st (index 30) completes the 5 minutes.
        state, actions = feed([66.0] * 40)
        self.assertEqual(actions, [(30, TURN_ON)])
        self.assertTrue(state.dehumidifier_on)

    def test_no_action_one_reading_before_five_minutes(self):
        _, actions = feed([66.0] * 30)            # 290 s above the threshold
        self.assertEqual(actions, [])

    def test_exactly_65_does_not_count_as_humid(self):
        _, actions = feed([65.0] * 40)
        self.assertEqual(actions, [])

    def test_reading_at_65_restarts_the_five_minutes(self):
        _, actions = feed([66.0] * 20 + [65.0] + [66.0] * 31)
        self.assertEqual(actions, [(51, TURN_ON)])

    def test_gap_longer_than_max_gap_restarts_the_five_minutes(self):
        state, _ = feed([66.0] * 20)
        resumed = START + 19 * PERIOD + timedelta(seconds=40)   # three readings missing
        _, actions = feed([66.0] * 31, state=state, start=resumed)
        self.assertEqual(actions, [(30, TURN_ON)])

    def test_turns_off_only_below_55(self):
        on_state, _ = feed([66.0] * 31)
        later = START + 31 * PERIOD
        state, actions = feed([60.0, 55.0, 55.0, 54.9, 50.0], state=on_state, start=later)
        self.assertEqual(actions, [(3, TURN_OFF)])
        self.assertFalse(state.dehumidifier_on)

    def test_out_of_order_reading_is_refused(self):
        state, _ = feed([50.0, 51.0])
        with self.assertRaises(ValueError):
            advance(state, START, 52.0)


if __name__ == "__main__":
    unittest.main()
