"""Looks back at all the other tests, so it runs last, because of its name."""

from expectations import EXPECTED, expectation


def test_nothing_was_changed(state_before, system_state):
    now = system_state()
    changed = {
        name: (state_before.get(name, "was not there"), now.get(name, "is gone"))
        for name in state_before.keys() | now.keys()
        if state_before.get(name) != now.get(name)
    }
    assert changed == {}


def test_every_expectation_is_still_needed(all_that_ran, distribution):
    used = {expectation(ran, distribution) for ran in all_that_ran}
    unused = [
        expected.command
        for expected in EXPECTED
        if distribution in expected.on and expected.always and expected not in used
    ]
    assert unused == [], "Remove these from expectations.py, or say where they still apply."
