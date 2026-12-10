from heatzie.cli import exit_code


def test_exit_code_is_zero_when_both_children_exit_cleanly(capsys):
    assert exit_code({"collector": 0, "ui": 0}) == 0
    assert capsys.readouterr().err == ""


def test_exit_code_reports_each_failing_child_and_returns_the_first(capsys):
    assert exit_code({"collector": 0, "ui": -15}) == -15
    assert exit_code({"collector": 1, "ui": 2}) == 1
    err = capsys.readouterr().err
    assert "ui exited with code -15" in err
    assert "collector exited with code 1" in err
    assert "ui exited with code 2" in err


def test_a_child_we_stopped_ending_on_sigterm_is_a_clean_stop(capsys):
    assert exit_code({"collector": 0, "ui": -15}, {"collector", "ui"}) == 0
    assert capsys.readouterr().err == ""
    assert exit_code({"collector": -15, "ui": 0}, {"ui"}) == -15  # the collector was not stopped by us
    assert exit_code({"collector": 0, "ui": 1}, {"ui"}) == 1  # a real failure while stopping still counts
