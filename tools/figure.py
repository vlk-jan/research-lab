"""`lab figure` run by an agent of the Lab: the app's `lab` script calls this. It asks the running Lab, which runs the
fig.py of the page in a macOS sandbox that writes only the fig/ folder beside it, and prints what the script printed.

    LAB_DIR=<Lab folder> python3 <app>/tools/figure.py <page folder>

Ends with the code of the script, or with the Lab's refusal (one figure is drawn at a time).
"""
import os
import sys

import ask
import project

if __name__ == "__main__":
    if len(sys.argv) != 2 or not sys.argv[1]:
        sys.exit(f"Name the folder of the page: {project.LABREL}/lab figure <page folder>")
    folder, lab = os.path.abspath(sys.argv[1]), os.path.abspath(os.environ["LAB_DIR"])
    if folder.startswith(lab + os.sep):   # the Lab folder itself may be a link; below it the server takes none
        folder = project.LAB + folder[len(lab):]
    d = ask.call("/api/figure", dict(state=project.STATE, folder=folder), timeout=360)
    if d.get("error"):
        sys.exit(d["error"])
    print(d.get("out", ""), end="")
    sys.exit(d.get("code", 1))
