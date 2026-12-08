#!/usr/bin/env python3
"""Learning from Sahil's marks: bounded, versioned, reversible ranking nudges.

Off by default and inert. The idea check reads this file only when learning is
switched on or impressions are being recorded.
"""

import os
import sys

SCRIPT_NAME = os.path.basename(__file__)
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))


def on_idea_check(radar, idea, answer, now):
    """Called by the idea check. Returns a note for the answer, or None."""
    return None


def main(argv):
    print(f"{SCRIPT_NAME}: nothing to do yet", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
