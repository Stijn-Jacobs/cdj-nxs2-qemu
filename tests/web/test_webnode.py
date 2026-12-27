# SPDX-License-Identifier: GPL-2.0-or-later
"""tests/web/webnode.py: a web test that needs node skips without it on a
developer's machine and fails without it under CI."""
import pytest

from webnode import REASON, in_ci, needs_node


@pytest.mark.parametrize("value, ci", [
    ("true", True), ("1", True), ("yes", True), ("", False), ("0", False), ("false", False), ("False", False),
])
def test_ci_is_read_from_the_ci_variable(value, ci):
    assert in_ci({"CI": value}) is ci
    assert in_ci({}) is False


def test_with_node_the_test_runs_as_it_is():
    def with_node():
        pass
    wrapped = needs_node(with_node, node="/usr/bin/node", env={"CI": "true"})
    assert wrapped is with_node
    (mark,) = with_node.pytestmark
    assert mark.name == "skipif" and mark.args == (False,)


def test_without_node_outside_ci_it_skips():
    def local():
        pass
    wrapped = needs_node(local, node="", env={})
    (mark,) = wrapped.pytestmark
    assert mark.name == "skipif" and mark.args == (True,) and mark.kwargs["reason"] == REASON


def test_without_node_under_ci_it_fails():
    def under_ci(tmp_path):
        pass
    wrapped = needs_node(under_ci, node="", env={"CI": "true"})
    assert wrapped is not under_ci
    with pytest.raises(pytest.fail.Exception, match="CI is set but node is not on PATH"):
        wrapped(tmp_path=None)
