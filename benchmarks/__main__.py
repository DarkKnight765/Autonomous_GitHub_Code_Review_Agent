"""Run the same offline checks as CI, without fetching patches or calling Groq."""

import subprocess
import sys


def main():
    for study in (
        "benchmark",
        "score_history",
        "score_recall",
        "score_flow",
        "score_regressions",
        "score_cloud",
        "score_properties",
    ):
        command = [sys.executable, "-m", f"benchmarks.tools.{study}"]
        if study != "benchmark":
            command.append("--check")
        subprocess.run(command, check=True)


if __name__ == "__main__":
    main()
