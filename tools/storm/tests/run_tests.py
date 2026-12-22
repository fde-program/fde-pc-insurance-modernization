# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "pillow==13.0.0",
#   "langgraph==1.3.5",
#   "langgraph-checkpoint-sqlite==3.2.0",
#   "pytest==8.4.2",
# ]
#
# [tool.uv]
# exclude-newer = "2026-12-22T00:00:00Z"
# ///
"""Run the storm tools' tests in their own environment, apart from the app's.

    uv run --script tools/storm/tests/run_tests.py          # all tests
    uv run --script tools/storm/tests/run_tests.py -k cap   # extra pytest arguments pass through

Every test builds its own made-up images and SQLite files in a temporary folder. No real photo,
no network and no model is used, and nothing under .local/ or fixtures/ is read or written.
"""

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent

if __name__ == "__main__":
    args = [str(HERE), "-q", "-o", "addopts=", "-p", "no:cacheprovider", *sys.argv[1:]]
    sys.exit(pytest.main(args))
