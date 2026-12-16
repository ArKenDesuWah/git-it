"""Allow invoking gitit via `python -m gitit`."""

import sys

from gitit.cli import main

if __name__ == "__main__":
    sys.exit(main())
