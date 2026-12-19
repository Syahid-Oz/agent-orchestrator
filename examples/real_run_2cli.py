"""Two ShellAgentAdapter agents."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from real_run_common import run_scenario

if __name__ == "__main__":
    raise SystemExit(run_scenario("2cli", "cli", "cli"))
