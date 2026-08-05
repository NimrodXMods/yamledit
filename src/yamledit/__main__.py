"""Entry point for `python -m yamledit` and for the zipapp bundle."""
import sys

from yamledit.cli import main

if __name__ == "__main__":
    sys.exit(main())
