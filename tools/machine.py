"""Read the Lab’s last machine check from a running agent."""
import argparse
import json

import runlog


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("machine", help="machine name from lab.json")
    parser.add_argument("job", nargs="?", help="job id, required on a cluster")
    print(json.dumps(runlog.send(**{k: v for k, v in vars(parser.parse_args()).items() if v is not None}), indent=2))
