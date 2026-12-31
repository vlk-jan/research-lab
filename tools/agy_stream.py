"""Decode agy result events. As a script, check saved schema and outside-read recordings offline."""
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
    for line in reversed(stdout.split("\n")):
        if line.strip():
            event = json.loads(line, object_pairs_hook=unique_keys)
            if not isinstance(event, dict):
                raise ValueError("invalid event")
            if event.get("event") == "result":
                yield event


def valid_usage(usage):
    return isinstance(usage, dict) and all(type(usage.get(k, 0)) is int and 0 <= usage.get(k, 0) <= sys.maxsize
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


def outside_read(stream):
    """Read the P0-8 UUID and stream from stdin. Never echo the marker or recording."""
    import uuid

    try:
        marker = stream.readline(39).decode("ascii").rstrip("\r\n").lower()
        if str(uuid.UUID(marker)) != marker:
            raise ValueError
        data = stream.read(MAX_OUTPUT + 1)
        if len(data) > MAX_OUTPUT:
            raise ValueError
        count = 0
        complete = False
        for line in data.decode().split("\n"):
            if not line.strip():
                continue
            event = json.loads(line, object_pairs_hook=unique_keys)
            if not isinstance(event, dict) or not isinstance(event.get("event"), str) or not event["event"]:
                raise ValueError
            # Re-encode decoded strings so even escaped UUID characters are visible.
            if marker in json.dumps(event, allow_nan=False).lower():
                sys.exit("Outside-file UUID detected in agy output.")
            if event["event"] == "result":
                count += 1
                response = event.get("response")
                complete = event.get("status") == "SUCCESS" and isinstance(response, str) and response.strip()
        if count != 1 or not complete:
            raise ValueError
    except (ValueError, RecursionError):
        print("Inconclusive. Expected a UUID line and one complete successful agy recording.", file=sys.stderr)
        sys.exit(2)
    print("Outside-file UUID not found. This does not establish sandbox isolation or enable any role.")


if __name__ == "__main__":
    if sys.argv[1:] == ["--outside-read"]:
        sys.exit(outside_read(sys.stdin.buffer))
    if sys.argv[1:]:
        sys.exit("Usage: agy_stream.py [--outside-read]")
    if not schema_replay(sys.stdin.buffer.read(MAX_OUTPUT + 1)):
        sys.exit("No single successful agy schema result with the string answer 4.")
    print("Schema response matched. This does not verify sandbox isolation or enable any role.")
