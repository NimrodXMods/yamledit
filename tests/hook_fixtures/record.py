#!/usr/bin/env python3
"""Test hook: write everything it was given to $RECORD_TO as JSON."""
import json
import os
import sys

record = {
    "argv": sys.argv[1:],
    "env": {k: v for k, v in os.environ.items() if k.startswith("YAMLEDIT_")},
    "stdin": sys.stdin.read(),
}
with open(os.environ["RECORD_TO"], "w", encoding="utf-8") as handle:
    json.dump(record, handle)
