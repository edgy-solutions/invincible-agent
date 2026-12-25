"""THE MODEL LIBRARY'S OWN LOG IS OFF, AND NOTHING SET OUTSIDE TURNS IT ON.

BAML makes the engines' model calls. At its default level, `info`, it prints the whole prompt and the
whole reply of every call to the process's output, and so to the service log, which people read who were
never given what the prompt holds. `error` prints nothing of a failed call in 0.219.0, but that is the
library's choice and may change; `off` prints nothing.

Import this module before `baml_client`. The import is the whole of it: it sets `BAML_LOG`, which the
library reads at each call and which wins over its own `set_log_level`. Whatever the environment said
before is not used, and one line says so. (`BAML_LOG_LEVEL`, which the chart sets, is a name the library
does not read.)

What this costs: the library's own diagnostics of a model call are in no log. The engine's own line about
the failure stays.
"""
import os
import sys

NAME = "BAML_LOG"


def _turn_off() -> None:
    outside = os.environ.get(NAME, "off").strip().lower() != "off"
    os.environ[NAME] = "off"
    # Not a logger: this runs before an engine sets its logging up. The value itself is not repeated.
    print("model library: its own log is off, because it prints whole prompts and replies"
          + (f"; {NAME} was set from outside and is not used" if outside else ""),
          file=sys.stderr, flush=True)


_turn_off()
