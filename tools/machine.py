"""Read machine status or an approved remote run file from a running Lab agent."""
import argparse
import json

import runlog


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        "For --log and --fetch, use the machine name in lab.json, the experiment folder name, "
        "and a file path relative to the remote folder approved for this launch. "
        "For example, machine.py cluster --log sweep logs/train.txt. Omit the job id."))
    parser.add_argument("machine", help="machine name from lab.json")
    parser.add_argument("job", nargs="?", help="job id, required for cluster status")
    files = parser.add_mutually_exclusive_group()
    files.add_argument("--log", nargs=2, metavar=("EXPERIMENT", "PATH"), help="preview the last 100 lines within the final 64 KiB as UTF-8")
    files.add_argument("--fetch", nargs=2, metavar=("EXPERIMENT", "PATH"), help="copy up to 4 MiB of text or binary data without overwriting an existing result")
    args = parser.parse_args()
    request = dict(machine=args.machine)
    if args.log or args.fetch:
        if args.job is not None:
            parser.error("A job id is only for status checks.")
        request["experiment"], request["log" if args.log else "fetch"] = args.log or args.fetch
    elif args.job is not None:
        request["job"] = args.job
    print(json.dumps(runlog.send(**request), indent=2))
