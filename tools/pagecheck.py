"""`lab check` run by an agent of the Lab: the app's `lab` script calls this instead of uv, which may not run in the
agent's sandbox. It asks the running Lab, which checks the pages with its own Python, and prints the report.

    LAB_DIR=<Lab folder> python3 <app>/tools/pagecheck.py

Ends with the code of the check, or with the Lab's refusal (one check runs at a time).
"""
import sys

import ask
import project

if __name__ == "__main__":
    d = ask.call("/api/pagecheck", dict(state=project.STATE), timeout=660)   # the Lab at that port checks only the project it serves
    if d.get("error"):
        sys.exit(d["error"])
    print(d.get("out", ""), end="")
    sys.exit(d.get("code", 1))
