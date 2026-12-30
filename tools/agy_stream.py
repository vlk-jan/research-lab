"""Decode agy result events. As a script, check a saved 2+2 schema response offline."""
import json
import sys

MAX_OUTPUT = 4 * 1024 * 1024


def unique_keys(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("ambiguous JSON")
    return out


def results(stdout):
    """Newest first. The live adapter uses the last result and the replay requires exactly one."""
    for line in reversed(stdout.splitlines()):
        if line.strip():
            event = json.loads(line, object_pairs_hook=unique_keys)
            if not isinstance(event, dict):
                raise ValueError("invalid event")
            if event.get("event") == "result":
                yield event


def valid_usage(usage):
    return isinstance(usage, dict) and all(type(usage.get(k, 0)) is int and usage.get(k, 0) >= 0
                                           for k in ("input_tokens", "cache_read_tokens", "output_tokens"))


def schema_replay(data):
    if len(data) > MAX_OUTPUT:
        return False
    try:
        result, = results(data.decode())
        answer = json.loads(result["response"], object_pairs_hook=unique_keys)
        return (result.get("status") == "SUCCESS" and valid_usage(result.get("usage", {}))
                and isinstance(answer, dict) and answer.get("answer") == "4")
    except (ValueError, KeyError, TypeError, RecursionError):
        return False


if __name__ == "__main__":
    if not schema_replay(sys.stdin.buffer.read(MAX_OUTPUT + 1)):
        sys.exit("No single successful agy schema result with the string answer 4.")
    print("Schema response matched. This does not verify sandbox isolation or enable any role.")
