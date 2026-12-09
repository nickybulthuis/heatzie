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
