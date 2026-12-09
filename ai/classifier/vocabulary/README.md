# `vocabulary`

The names every layer shares — tables and Literals, no decisions: criterion types and which answer types each takes, label kinds, value formats, yes / no labels, the aggregate rules and levels (and _rules_phrase, the one helper that phrases them), the modes and prompt styles, the criterion name cap. (A criterion's DEFAULT aggregate is a decision: api.criterion_options.default_aggregate.)

## Modules

| Module | What it holds |
|---|---|
| `modality.py` | options.mode's values (Mode / MODES, DEFAULT_MODE, READOUT_MODES) and the prompt styles a builder takes (PROMPT_STYLES). |
| `ruleset.py` | The aggregate-rule tables: AggregateRule / AGGREGATE_RULES, the two levels, which rules each answer type takes (ANSWER_RULES), each type's default rules (LABEL_ / HITS_ / VALUE_ / TEXT_RATING_AGGREGATE) and _rules_phrase (the rules phrased for a sentence). Which default a criterion gets is api.criterion_options.default_aggregate. |
| `settings.py` | CRITERION_NAME_MAX_CHARS (CLASSIFIER_CRITERION_NAME_MAX_CHARS): a criterion's and options.reference.criterion's name cap. |
| `taxonomy.py` | The criterion taxonomy: CriterionType, ANSWER_TYPES / AnswerType, THE table of which criterion type takes which answer type (+ the defaults and the fixed rating), LabelKind, ValueFormat, the yes / no labels and default pass blocks. Each Literal sits beside the tuple a test pins it to. |

## Environment variables

- CLASSIFIER_CRITERION_NAME_MAX_CHARS

## Rules

- ANSWER_TYPES_BY_CRITERION is THE one table of which criterion type takes which answer type (llm: rating default, hits, label, value; text: hits default, rating; cv / detector: none — a fixed rating)
- A Literal sits beside the tuple a test pins it to (Mode / MODES, AnswerType / ANSWER_TYPES, LabelKind, ValueFormat)
