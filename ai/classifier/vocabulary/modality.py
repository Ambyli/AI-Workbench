"""options.mode's values (Mode / MODES, DEFAULT_MODE, READOUT_MODES) and the prompt styles a builder
takes (PROMPT_STYLES).
"""

from __future__ import annotations

from typing import Literal

# reasoned  the scoring call, as every criterion always ran (null = this);
# fast      the one-token readout alone;
# adaptive  the readout, then — when it is unsure (its confidence under the
#           threshold) or could not be read (incomplete / capped) — the
#           reasoned scoring call on the ESCALATION model.
MODES: tuple[str, ...] = ("reasoned", "fast", "adaptive")

# How an llm criterion's model answers (options.mode), null = DEFAULT_MODE.
# Written out for type checkers (a Literal cannot take a variable); a test
# pins typing.get_args(Mode) == MODES.
Mode = Literal["reasoned", "fast", "adaptive"]

DEFAULT_MODE: str = "reasoned"  # what options.mode null means
# The modes that start with the readout: they need a `fast:` block on the
# criterion's model (api/criterion_options.py reads_out). References guide
# them like any criterion the model answers (ZT-603 phase 7b): each guided
# readout, and an adaptive criterion's escalation, is shown the examples.
READOUT_MODES: tuple[str, ...] = ("fast", "adaptive")
# The prompts build_llm_prompt writes (llm/prompts.py `style`; llm/ never
# imports api/). Adaptive has none of its own: its readout is the fast prompt
# and its escalation the reasoned one.
PROMPT_STYLES: tuple[str, ...] = ("reasoned", "fast")
