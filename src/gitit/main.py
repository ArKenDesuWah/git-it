"""Backward-compatible entrypoint module delegating to `gitit.cli`."""

import sys

from gitit.cli import main

if __name__ == "__main__":
    sys.exit(main())
