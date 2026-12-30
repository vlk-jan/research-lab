"""Ask the owner for Python packages or read the result. This tool never installs anything."""
import argparse
import re

PREFIX = "Package request: "
SPEC = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?(?:==[0-9]+(?:\.[0-9]+)*)?")
FILE = re.compile(r"\.(?:whl|zip|tar|gz|bz2|xz|txt|in|lock|toml|py)$", re.I)


def valid(specs):
    return 1 <= len(specs) <= 16 and all(len(s) <= 128 and SPEC.fullmatch(s) and not FILE.search(s.split("=")[0]) for s in specs)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("packages", nargs="*")
    ap.add_argument("--why")
    ap.add_argument("--who")
    ap.add_argument("--status", action="store_true")
    a = ap.parse_args(argv)
    if a.status:
        import work
        for w in work.load():
            if isinstance(w, dict) and str(w.get("name")).startswith(PREFIX) and (not a.who or a.who == w.get("who")):
                print(w["name"], w.get("status"), w.get("package_output") or "", sep="\n")
        return
    if not a.who or not a.why:
        ap.error("Give --who and --why.")
    if not valid(a.packages):
        ap.error("Give 1–16 package names, optionally pinned like numpy==2.2.1. No files, links or options.")
    why = " ".join(a.why.split())
    if not why or len(why) > 600:
        ap.error("Explain why in 1–600 characters.")
    import work
    work.main(["wait", PREFIX + " ".join(a.packages), "--note=" + why, "--who=" + a.who, "--no-log"])
    print("Waiting for the owner in Needs you. Check the result with package_request.py --status.")


if __name__ == "__main__":
    main()
