# SPDX-License-Identifier: GPL-2.0-or-later
"""Node for the web tests: where it is, and what a test that needs it does
without it. On a developer's machine a missing node skips the test. Under CI
(the CI variable set, as GitHub Actions and most other runners set it) it
fails the test instead: the workflow installs node, so a missing one means the
runner changed, and a silent skip would report the browser build as tested
when nothing ran."""
import functools
import os
import shutil

import pytest

NODE = shutil.which("node")
REASON = "no node on PATH"


def in_ci(env=None):
    v = (os.environ if env is None else env).get("CI", "").strip().lower()
    return v not in ("", "0", "false", "no")


def needs_node(test, node=None, env=None):
    """Skip `test` without node, or under CI fail it. `node` and `env` stand in
    for the real lookup and environment in this module's own tests."""
    node = NODE if node is None else node or None
    if node or not in_ci(env):
        return pytest.mark.skipif(not node, reason=REASON)(test)

    @functools.wraps(test)
    def missing(*args, **kwargs):
        pytest.fail("CI is set but node is not on PATH: the workflow's setup-node step "
                    "did not run, so the browser build would go untested", pytrace=False)
    return missing
