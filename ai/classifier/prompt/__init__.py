"""The frame every scoring-type call shares (the scoring call, the box loop, the escalation, the
guided calls): the system sentences, the source sentence, the shared reasoned / fast request bodies,
a system prompt with the model's reasoning line (_system_prompt: the system_line rule, never on
Muse), a reference example as the scoring call shows it (ReferenceExample) and the guided prefix,
the text cut to the model's budget, the fast marker strip. The scoring call's request itself, and
every other prompt builder, is still llm.prompts' (build_llm_prompt).
"""
