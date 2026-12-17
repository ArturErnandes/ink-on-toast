"""Validate a local issue bundle or export the public JSON Schema."""

import argparse
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from . import Issue, load_issue


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("schema", help="Print JSON Schema to stdout")
    validate = commands.add_parser("validate", help="Check an issue and its local assets")
    validate.add_argument("path", type=Path)
    args = parser.parse_args()

    if args.command == "schema":
        print(json.dumps(Issue.model_json_schema(), ensure_ascii=False, indent=2))
        return 0

    try:
        issue = load_issue(args.path)
    except ValidationError as exc:
        for error in exc.errors(include_input=False, include_url=False):
            field = ".".join(map(str, error["loc"])) or "issue"
            # Pydantic includes the raw discriminator in unknown-tag messages.
            message = "unknown block type" if error["type"] == "union_tag_invalid" else error["msg"]
            print(f"{field}: {message}", file=sys.stderr)
        return 1
    except (OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1

    counts = f"{len(issue.stories)} stories, {len(issue.sources)} sources"
    print(f"Issue {issue.number:03d} OK — {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
