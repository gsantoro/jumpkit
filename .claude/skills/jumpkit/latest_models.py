#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Print the newest catalog model for each exact GPT variant on a pi provider."""

import argparse
import re
import subprocess
import sys


def latest_models(catalog: str, provider: str) -> list[str]:
    latest = {}
    for line in catalog.splitlines():
        fields = line.split()
        if len(fields) < 2 or fields[0] != provider:
            continue
        match = re.fullmatch(r"(gpt)-(\d+(?:\.\d+)*)(?:-([a-z][a-z0-9-]*))?", fields[1])
        if not match:
            continue
        family, version, variant = match.groups()
        key = (family, variant or "")
        numbers = tuple(int(part) for part in version.split("."))
        # shortcut: trailing zero versions compare equally, revisit if catalog assigns them distinct meanings.
        numbers = numbers + (0,) * max(0, 10 - len(numbers))
        if key not in latest or numbers > latest[key][0]:
            latest[key] = (numbers, fields[1])
    return [f"{provider}/{latest[key][1]}" for key in sorted(latest)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("provider", help="Exact pi provider, e.g. openai")
    args = parser.parse_args()
    try:
        catalog = subprocess.run(
            ["pi", "--list-models"], capture_output=True, text=True, check=True, timeout=30
        ).stdout
    except (OSError, subprocess.SubprocessError) as error:
        print(f"Cannot read pi model catalog: {error}", file=sys.stderr)
        return 1
    models = latest_models(catalog, args.provider)
    if not models:
        print(f"No versioned GPT models found for {args.provider}", file=sys.stderr)
        return 1
    print("\n".join(models))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
