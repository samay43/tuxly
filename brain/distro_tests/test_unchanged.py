"""Runs last, because of its name."""


def test_nothing_was_changed(state_before, system_state):
    now = system_state()
    changed = {
        name: (state_before.get(name, "was not there"), now.get(name, "is gone"))
        for name in state_before.keys() | now.keys()
        if state_before.get(name) != now.get(name)
    }
    assert changed == {}


def test_that_is_skipped():
    import pytest

    pytest.skip("on purpose")
