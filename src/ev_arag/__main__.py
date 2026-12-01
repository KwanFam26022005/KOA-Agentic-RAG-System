"""Task 20 command line. An explicitly supplied env file is read in-process."""
import argparse
import importlib
import os
from pathlib import Path
import re
import sys

from .common import Failure

COMMANDS = ("smoke", "harness", "evaluation", "analysis", "benchmark", "local_validation", "costs", "status")


def load_env_file(path):
    try:
        lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeError):
        raise Failure("EXPLICIT_KEY_FILE_UNREADABLE") from None
    entries = [m[1] for line in lines if (
        m := re.fullmatch(r"\s*(?:export\s+)?OPENROUTER_API_KEY\s*=\s*(.*?)\s*", line))]
    if len(entries) != 1:
        raise Failure("EXPLICIT_KEY_FILE_ENTRY_ABSENT_OR_AMBIGUOUS")
    raw = entries[0].split(" #", 1)[0].strip()
    token = raw[1:-1] if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\"" else raw
    if not token or any(c.isspace() for c in token):
        raise Failure("EXPLICIT_KEY_FILE_ENTRY_INVALID")
    os.environ["OPENROUTER_API_KEY"] = token


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file")
    parser.add_argument("command", choices=COMMANDS)
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    try:
        if args.env_file:
            load_env_file(args.env_file)
        target = importlib.import_module(f".{args.command}", __package__)
        sys.argv = [args.command, *args.arguments]
        if hasattr(target, "main"):
            return target.main()
        if args.command == "benchmark":
            import json
            print(json.dumps(target.build(), ensure_ascii=False, indent=2))
        elif args.command == "local_validation":
            target.local()
    except Failure as exc:
        print(exc.code, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
