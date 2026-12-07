#!/usr/bin/env python3
"""GitRadar library clean-up tool (Stage 2).

One tool, one flow, for every change to the library of repo pages:

  plan     read a copy of the library, work out the changes, write a plan
           folder (the changes, a diff, a summary). Writes nothing else.
  approve  record who said yes to exactly that plan.
  apply    write the planned pages, under the library's own lock, with a
           backup, a check afterwards and one local commit.
  undo     put the backed-up pages back.

A change is a pure function of a page's text, so a second plan on a cleaned
library is empty. Nothing here makes a network call or a model call, and
nothing runs unless an operator runs it: the radar script is not changed.
"""

import os
import re

SCRIPT_NAME = os.path.basename(__file__)

# A header field whose closing "---" is stuck to the end of the line:
#   what_we_did: ---
GLUED_FIELD = re.compile(r"^([a-z_]+):[ \t]*(.*?)[ \t]*---[ \t]*$")


def repair_header(text):
    """Put a glued closing "---" on its own line; change nothing else.

    A page whose last header field carries the closing marker on the same
    line (``what_we_did: ---``) never closes its header for a strict reader.
    The marker moves to its own line and an empty value becomes ``""``, the
    way every other page writes it. A page with no header, a header that
    already closes, or no glued field comes back unchanged, byte for byte.
    """
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return text
    for index in range(1, len(lines)):
        line = lines[index]
        if line.strip() == "---" or line.startswith("#"):
            return text
        match = GLUED_FIELD.match(line)
        if match:
            value = match.group(2).strip() or '""'
            lines[index:index + 1] = [f"{match.group(1)}: {value}", "---"]
            return "\n".join(lines)
    return text
