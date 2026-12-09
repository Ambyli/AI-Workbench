# `units`

The exact unit (one criterion x item answer): its distribution, the Unit and its builders, reading a resolved options.answer, THE one place a verdict is read off a unit (units.judging: judge_rating, judge_hits_llm, judge_hits_text, judge_label, judge_value, readout_rating, readout_count), THE one place a level applies its rule (units.combining), the text criterion's need, reason and match record (units.rubric), detail.unit (units.detail), stored-number rounding, and a guided mean pooled into one answer (units.pooling).

## Modules

| Module | What it holds |
|---|---|
| `answering.py` | Reading a resolved options.answer: its type (answer_type_of, is_label / is_hits / is_value) and kind, its pass block (pass_block, has_verdict, rating_pass), its labels (labels_of, pass_indexes) and an llm count's need (hits_need). |
| `combining.py` | THE one place a level applies its rule: combine / pick / pick_hits per answer type, and the rule alias (normal_rule: 'all' reads as 'worst'). |
| `detail.py` | detail.unit: UnitField, UNIT_DETAIL per answer type, report / report_for / reporting, handed_up, attach (THE one writer of a unit's detail.unit). Imported as units_detail. |
| `distribution.py` | A unit's distribution: Bucket, Dist and its builders (from_buckets, from_probs, point_dist, likeliest), bucket_order (its sort key), index_probs (a label distribution as {index: p}), and as_dist (a measured common.logprobs Distribution as unit buckets). |
| `judging.py` | THE one place a verdict is read off a unit (CLAUDE.md's list, literally): judge_rating (a rating through scoring.banding.verdict_from_score), normalised_score, judge_hits_llm, judge_hits_text with the text rubric's near miss (rate_closeness, _near_miss), judge_label, judge_value, rating_bands (THE one P(band) of a rating distribution under a pass block), readout_rating / readout_count, bands, verdict_of, label_confidence. |
| `pooling.py` | A guided mean judged as ONE answer (the user's rule C): Pool, pool_readouts, pool_stated, pooled_support. |
| `rounding.py` | A stored number: as_number (rounded on its side of each line), rounded (a float as a detail stores it), score_text / value_text (a number as words show it). |
| `rubric.py` | The text criterion's need, reason and match record as a unit carries them: text_need / pass_min (the need: pass.min), hits_reason and its line (the reason sentence), match_record / match_tail (the match record). Read by analysis.aggregate's text hits level, analysis.text_eval, api.schemas and units.judging; the rubric's SCORE is units.judging.judge_hits_text. |
| `settings.py` | DETAIL_FLOAT_DECIMALS (stored-number precision), LABEL_PASS_ABOVE (a label's P(pass) line), FUZZY_CREDIT_FLOOR (the text rubric's near-miss floor). |
| `unit.py` | The Unit and its four builders (rating_unit, hits_unit, label_unit, value_unit). Imported as units_unit (unit is a local in its importers). |
| `wording.py` | The unit contract's caller-facing sentences (UNIT_NOTE), the censored-count mark, the text rubric's reason sentences (TEXT_REASON_*). |

## Environment variables

None.

## Rules

- units/judging.py is THE one place a verdict is read off a unit (judge_rating, judge_hits_llm, judge_hits_text, judge_label, judge_value, readout_rating, readout_count) — CLAUDE.md's list, literally; a rating's verdict goes through scoring.banding.verdict_from_score
- THE one place a level applies its rule (units.combining: combine / pick); no level computes a combined distribution, P(pass) or bands
- Outcome.unit is in memory only; units.detail.attach is the ONE writer of detail.unit; detail.aggregate.units hands every member's unit up unchanged
- A number is rounded only to be stored, on its side of each line (units.rounding.as_number)

## From units/__init__.py

Units: what every criterion is judged on, and what each level hands up (ZT-603 phase 3b).

A criterion answers in one of four answer types — ``rating`` (a 1-10 score), ``hits`` (a
count), ``label`` (one label of a list; ``kind`` yesno / choice / levels) or ``value`` (the value
read off the page, in its ``format``; PASS when found) — and every unit it produces is a
:class:`Unit`: the POINT its verdict is read from and the unit's OWN distribution of that
quantity (a readout's, a measured one, one-hot for a stated label, else one point; a value has
none — its point is the value and ``found`` its verdict), exact and in memory (``Outcome.unit``;
the result reports it as ``detail.unit``).

This package is the ONE place a verdict is read off a unit (``judging``: :func:`judge_rating`,
:func:`judge_hits_llm`, :func:`judge_hits_text`, :func:`judge_label`, :func:`judge_value`; a
readout's :func:`readout_rating` / :func:`readout_count`), the one place a level applies its rule
to its members' units (``combining``: :func:`combine`), the one place a guided ``mean`` pools a
unit's reference-guided calls into ONE answer judged as one is (``pooling``:
:func:`pool_readouts`, :func:`pool_stated` — the user's rule C, never a level's formula) and the
one place a unit is reported (``detail``: :func:`report`, :func:`handed_up`). A level's rule is its type's
formula: any / worst / all PICK a member (:func:`pick`), mean averages the members'
points (unrounded), sum adds them (hits), a label mean mixes the members' probabilities (phase
3). Nothing is invented on the way up: a level reports its formula's result only — a rating /
hits level its point, a label level the distribution its formula reads (the picked member's own,
or the mixture) — and hands EVERY member's unit up unchanged (``detail.aggregate.units``, nested
by :func:`handed_up`), so a stored result keeps what a corrected formula would need.

    settings.py       its constants — DETAIL_FLOAT_DECIMALS, LABEL_PASS_ABOVE, FUZZY_CREDIT_FLOOR
    wording.py        its sentences — UNIT_NOTE, HITS_CENSORED_MARK, TEXT_REASON_*
    answering.py      a resolved options.answer — answer_type_of, is_label, is_hits, is_value,
                      kind_of, pass_block, has_verdict, rating_pass, labels_of,
                      pass_indexes, hits_need
    distribution.py   a unit's distribution — Bucket, Dist, from_buckets, from_probs,
                      point_dist, likeliest, bucket_order, index_probs, as_dist
    unit.py           the unit — Unit, and its builders rating_unit, hits_unit, label_unit,
                      value_unit
    rounding.py       numbers as stored and printed — as_number, rounded, score_text,
                      value_text
    rubric.py         the text criterion's need, reason and match record — text_need, pass_min,
                      hits_reason, match_record, match_tail
    judging.py        a verdict read off a unit — judge_rating, judge_hits_llm,
                      judge_hits_text, rate_closeness, judge_label, judge_value, rating_bands,
                      bands, verdict_of, label_confidence, readout_rating, readout_count,
                      normalised_score
    combining.py      a level's rule — combine, pick, pick_hits, normal_rule
    pooling.py        a guided mean judged as one answer — Pool, pool_readouts, pool_stated,
                      pooled_support
    detail.py         detail.unit — report, report_for, reporting, handed_up, attach, UNIT_DETAIL
                      (a UnitField per key)

Numbers are exact (``fractions.Fraction``) end to end: a mean is never rounded before it is
judged; a caller-sent float (a pass line, a fuzzy threshold, a weight) and a ``best_ratio`` enter
as the decimal they were written as (``common.exactness.exact``); a number is rounded only to be
stored or printed, and then on the same side of each of its criterion's lines (:func:`as_number`).

Imports the standard library, ``vocabulary``, ``scoring`` and ``common`` only, so ``llm/``,
``api/`` and ``analysis/`` all import it. Inside, a submodule imports only those listed above it,
so the package has no cycle. A caller imports the submodule that defines a name
(``units.combining.combine``, ``from units.unit import Unit``); ``__init__.py`` re-exports
nothing.
