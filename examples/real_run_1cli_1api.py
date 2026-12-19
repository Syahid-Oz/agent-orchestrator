"""One ShellAgentAdapter + one HttpAgentAdapter."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from real_run_common import run_scenario

if __name__ == "__main__":
    raise SystemExit(run_scenario("1cli_1api", "cli", "api"))
