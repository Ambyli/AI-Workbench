# `prompt`

The frame every scoring-type call shares (the scoring call, the box loop, the escalation, the guided calls): the system sentences, the source sentence, the shared reasoned / fast request bodies, a system prompt with the model's reasoning line (_system_prompt: the system_line rule, never on Muse), a reference example as the scoring call shows it (ReferenceExample) and the guided prefix, the text cut to the model's budget, the fast marker strip. The scoring call's request itself, and every other prompt builder, is still llm.prompts' (build_llm_prompt).

## Modules

| Module | What it holds |
|---|---|
| `budgeting.py` | What a call is sent of the document text: the text layer cut to the model's budget (_budgeted, _Sent, _text_sent). |
| `exemplar.py` | ReferenceExample (one guided example as the scoring call shows it: caption, image) and the guided prefix / system sentence. |
| `frame.py` | The scoring call's shared layout: the source sentence, the reasoned and fast request bodies shared by the answer types (_answer_body, _fast_body), and _system_prompt (an instruction plus the model's reasoning line when its entry has reasoning.style: system_line — never on Muse, whose depth rides in chat_template_kwargs), and _image_and_text (the user turn: a prefix, the page image, the text). |
| `marking.py` | strip_markers: the fast prompt's marker characters stripped from a name or a label. |
| `wording.py` | The scoring call's SYSTEM sentences (role, the source sentences and their text-only twins, confidence, JSON-only — which every small call's base system prompt ends with too), the DOCUMENT TEXT heading, the readout's system lines, a reference example's guard / heading / captions. |

The package has no `settings.py`: it has no tunables of its own.

## Environment variables

None.

## Rules

- Every sentence of the scoring call's SYSTEM prompt is in prompt.wording (pinned by GOLDEN, REASONED_PROMPT_PINS, FAST_GOLDEN): change only on purpose. The one exception today is FAST_VALUE_SYSTEM_LINE (the fast value call's system line), which is still config's
