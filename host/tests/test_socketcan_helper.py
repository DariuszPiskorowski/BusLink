"""Build the native helper against mocked socket calls on Linux."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def helper(tmp_path_factory):
    compiler = shutil.which("cc")
    if sys.platform != "linux" or not compiler:
        pytest.skip("Linux C compiler required")
    target = tmp_path_factory.mktemp("can-helper") / "mock-helper"
    source = Path(__file__).with_name("socketcan_helper_mock.c")
    subprocess.run(
        [compiler, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", str(source),
         "-Wl,--wrap=socket,--wrap=setsockopt,--wrap=sendto,--wrap=recvfrom", "-o", str(target)],
        check=True,
    )
    return target


@pytest.mark.parametrize("case", ["classic", "fd", "tsg3", "down", "match", "match-down"])
def test_configure_can(helper, case):
    subprocess.run([helper, case], check=True)


@pytest.mark.parametrize(("args", "message"), [
    (["can1", "fd", "500000", "500000", "125", "6", "6", "3", "3",
      "50", "13", "14", "12", "13"], "Invalid CAN FD timing"),
    (["rollback-up"], "Rollback succeeded: previous CAN configuration and UP state restored"),
    (["rollback-down"], "Rollback succeeded: previous CAN configuration and DOWN state restored"),
    (["rollback-fail"], "Rollback failed (restoring CAN timing and mode)"),
    (["rounding"], "Rollback succeeded: previous CAN configuration and UP state restored"),
    (["virtual"], "expected a Linux CAN controller"),
    (["eth0", "classic", "250000"], "Usage:"),
    (["can1", "fd", "250000", "200000"], "Invalid CAN bitrate"),
    (["can1", "classic", "250000;"], "Invalid CAN bitrate"),
])
def test_configure_rejected(helper, args, message):
    result = subprocess.run([helper, *args], capture_output=True, text=True)
    assert result.returncode == 1
    assert message in result.stderr
