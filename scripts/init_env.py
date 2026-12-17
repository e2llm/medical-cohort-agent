#!/usr/bin/env python3
"""Create a local, owner-readable configuration. Existing files are never overwritten."""
import os
from pathlib import Path
from secrets import token_hex

ROOT = Path(__file__).resolve().parents[1]


def initialize(root):
    target = root / ".env"
    config = (root / ".env.example").read_text(encoding="utf-8")
    for name in ("ELASTIC_PASSWORD", "KIBANA_PASSWORD", "KIBANA_ENCRYPTION_KEY"):
        marker = f"\n{name}=\n"
        if config.count(marker) != 1:
            raise ValueError(f"Expected a single empty {name} setting in .env.example")
        config = config.replace(marker, f"\n{name}={token_hex(24)}\n")
    with os.fdopen(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
        out.write(config)


if __name__ == "__main__":
    try:
        initialize(ROOT)
    except FileExistsError:
        raise SystemExit("Existing .env preserved. See README.md for upgrade instructions.")
    print("Created .env with random local credentials. Set your model endpoints before running setup.")
