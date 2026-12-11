"""Measure how well the vision model actually grounds — before you trust it.

Step 0 of phase 3 of the regions plan (kept outside the repo, in the operator's Claude project folder), kept as a script because the question
it answers is empirical and deployment-specific: *does asking Muse Glimmer for
a bounding box produce a usable one often enough to build on?* The enforcement
loop (`llm/boxes.py`) is designed for the answer being "not always", but the
numbers decide how to configure it — and whether the open-vocabulary detector
should be the primary source with the LLM as the fallback rather than the
other way round.

It also measures what REFERENCE EXAMPLES do to the loop (ZT-527, the
`CLASSIFIER_REFERENCE_BOX_ASK` / `_REFINE` / `_VERIFY` knobs): the same
images and criteria run once per CONFIGURATION — which of the ask, refine and
verify calls are shown the examples — repeated, and with a TRUTH file every
accepted box is scored against where the feature really is. The knobs'
defaults come from these numbers; nothing is defaulted on before it is
measured.

**This has to run where the model is.** It talks to a registry model's URL
directly (`models.yaml`; the default is the `muse-glimmer` container on
`ai_shared`, `--model <id>` picks another vision entry), so it runs ON the
box — in the classifier container, or on the host with the port published. It
cannot be run from a laptop with no GPU behind it.

Usage::

    # Inside the classifier container, against the bundled fixtures
    docker exec classifier uv run --no-sync python bin/grounding_experiment.py

    # A directory of your own photos plus the criteria to look for
    uv run --no-sync python bin/grounding_experiment.py \\
        --images /data/roof-photos \\
        --criteria /data/roof-criteria.json \\
        --attempts 3 --out /data/grounding.json

    # The same against another registry model (GET /models)
    uv run --no-sync python bin/grounding_experiment.py --model qwen2.5-vl

    # boxes.mode fast against reasoned on one fast-capable model (ZT-603
    # phase 4): one run per mode, then the gate over both sets' files
    uv run --no-sync python bin/grounding_experiment.py --images /data/grounding_ops/images \\
        --truth /data/grounding_ops/truth.json --model qwen3.8-solo --configs off \\
        --box-mode reasoned --out /data/grounding_ops/p4_ge_B_grid.json
    uv run --no-sync python bin/grounding_experiment.py --images /data/grounding_ops/images \\
        --truth /data/grounding_ops/truth.json --model qwen3.8-solo --configs off \\
        --box-mode fast --out /data/grounding_ops/p4_ge_C_grid.json
    uv run --no-sync python bin/grounding_experiment.py --max-rate-loss 0.05 --gate \\
        /data/grounding_ops/p4_ge_B_grid.json,/data/grounding_holdout/p4_ge_B_grid.json \\
        /data/grounding_ops/p4_ge_C_grid.json,/data/grounding_holdout/p4_ge_C_grid.json

    # With and without reference examples, scored against the truth file.
    # The container has no unit-tests/ folder, so copy the two bills and the
    # truth file into its data volume, then run once per bill as the
    # reference (the reference image is never its own candidate):
    docker exec classifier mkdir -p /data/grounding
    docker cp unit-tests/classifier/documents/utility_bill.jpeg   classifier:/data/grounding/
    docker cp unit-tests/classifier/documents/utility_bill_2.jpeg classifier:/data/grounding/
    docker cp unit-tests/classifier/documents/grounding_truth.json classifier:/data/grounding/
    docker exec classifier uv run --no-sync python bin/grounding_experiment.py --images /data/grounding \\
        --truth /data/grounding/grounding_truth.json \\
        --reference-image /data/grounding/utility_bill_2.jpeg --out /data/grounding/ref2.json
    docker exec classifier uv run --no-sync python bin/grounding_experiment.py --images /data/grounding \\
        --truth /data/grounding/grounding_truth.json \\
        --reference-image /data/grounding/utility_bill.jpeg --out /data/grounding/ref1.json

    # Stored references (CLASSIFIER_REFERENCE_DIR) as the examples instead
    uv run --no-sync python bin/grounding_experiment.py --images /data/grounding \\
        --truth /data/grounding/grounding_truth.json --references r0123456789ab

    # A test set of many pages, in two steps (every page x criterion x config
    # at once is hours). Copy the set in — images/, truth.json and the set's
    # selection.json — and derive the groups (one per project: a project's
    # pages are likely one utility's, so never each other's example):
    docker exec classifier mkdir -p /data/grounding_ops
    docker cp images         classifier:/data/grounding_ops/images
    docker cp truth.json     classifier:/data/grounding_ops/truth.json
    docker cp selection.json classifier:/data/grounding_ops/selection.json
    docker exec classifier uv run --no-sync python bin/grounding_experiment.py \\
        --groups-from-selection /data/grounding_ops/selection.json \\
        --write-groups /data/grounding_ops/groups.json
    # Step 1 — the baseline, no examples, on everything; writes the pairs
    # that hit in under half their repeats:
    docker exec classifier uv run --no-sync python bin/grounding_experiment.py \\
        --images /data/grounding_ops/images --truth /data/grounding_ops/truth.json \\
        --configs off --write-failures /data/grounding_ops/failures.json \\
        --out /data/grounding_ops/baseline.json
    # Step 2 — the guided configurations on those pairs only, each example
    # another page of the set, outside the candidate's project:
    docker exec classifier uv run --no-sync python bin/grounding_experiment.py \\
        --images /data/grounding_ops/images --truth /data/grounding_ops/truth.json \\
        --subset /data/grounding_ops/failures.json \\
        --references-from-truth --groups /data/grounding_ops/groups.json \\
        --configs ask,refine,verify,all --out /data/grounding_ops/guided.json
    # The same with a FAIL example of a look-alike beside the PASS one, for
    # the criterion whose look-alikes are marked as the `usage look-alike`
    # decoy (pages without the real chart list it under `absent`, so a box
    # there is counted wrong and "not found" right):
    docker exec classifier uv run --no-sync python bin/grounding_experiment.py \\
        --images /data/grounding_ops/images --truth /data/grounding_ops/truth.json \\
        --subset /data/grounding_ops/failures.json \\
        --references-from-truth --groups /data/grounding_ops/groups.json \\
        --fail-from-decoys "usage look-alike=usage history" \\
        --configs ask,refine,verify,all --out /data/grounding_ops/guided_fail.json

``--criteria`` is a JSON object mapping file name to the criteria to ask
about, e.g.::

    {
      "house-01.jpg": ["solar panels", "a satellite dish"],
      "house-02.jpg": ["solar panels"]
    }

A bare list instead of an object applies those criteria to every image.

``--truth`` says where things really are, per file name: ``criteria`` —
the criteria to ask, each with EVERY real copy of it on the page —
``decoys`` — things never asked, used to name where a missed box landed (and,
with ``--fail-from-decoys``, as FAIL examples) — and ``absent`` — criteria
that are NOT on the page, asked anyway, where the right answer is no box at
all. Each box is ``[x1, y1, x2, y2]`` in ORIGINAL upright page pixels (the
frame regions are stored in); a bare box stands for a list of one. With it,
the criteria asked are the truth file's ``criteria`` plus its ``absent``
ones, and ``--criteria`` is ignored. ``unit-tests/classifier/documents/
grounding_truth.json`` holds the two photographed bills' logo, amount due and
account number — every copy: the header, the payment slip, bill 2's
right-hand page — and one decoy, the lines of text that name the utility
(what a model boxes when it mistakes the company name for the logo)::

    {"utility_bill.jpeg": {
        "criteria": {"the utility's logo": [[x1, y1, x2, y2], ...], ...},
        "decoys": {"text naming the utility": [[x1, y1, x2, y2], ...]},
        "absent": ["the monthly usage chart"]}, ...}

``absent`` (optional, a list of names; ``criteria`` may then be omitted)
measures the other half of identification: a page WITHOUT the feature,
usually with a look-alike on it (a bar graph that is not the usage chart —
mark it as a decoy). An absent criterion is asked exactly like any other —
it is in the image's criteria list — and its runs are scored ``expected:
"absent"``: CORRECT when the loop accepted no box (the model answered
``bbox: null``, or every attempt was rejected), WRONG when it accepted one;
``landed_on`` still names the decoy or criterion a wrong box landed on. A
name both in ``absent`` and in ``criteria`` or ``decoys`` is refused. Absent
pairs never count toward the hit rate: the summary reports them on their own
(below), and an absent pair is never a PASS example's source
(``--references-from-truth`` takes examples only from ``criteria`` boxes).

The examples: ``--reference-image <file>`` builds one PASS example per
criterion from that image's FIRST truth box for it — the composite exactly as a stored
reference renders it (``references.render.composite``, the box drawn with the
caller's ``manual`` stroke), the crop with ``llm.boxes.example_crop`` — and
never uses a page as its own example. ``--references r…`` reads stored
references from ``CLASSIFIER_REFERENCE_DIR`` and picks each criterion's
examples (matched by name, case-insensitive) the way a job does
(``analysis.references.JobReferences.box_examples``), skipping a candidate
whose file name a stored reference's page was saved from. The two fixture bills
are from different utilities (AEP Ohio, Ohio Edison), so bill-to-bill tests
generalisation, not the one-template case.

``--configs`` (default ``off,ask,refine,verify,all``) names which calls see
the examples: ``off`` none, ``ask`` / ``refine`` / ``verify`` that call
alone, ``all`` every one. Without examples only ``off`` runs. ``--repeats``
(default 5) runs each image x criterion x configuration that many times —
Muse samples at temperature 1.0, so one run of each is an anecdote.

``--references-from-truth`` (a set of many pages, with ``--truth``) takes
each example from the set itself: for every candidate x criterion x repeat,
ONE other page of the truth file with a box for that criterion, built from
its first box exactly as ``--reference-image`` builds one (cached per page
and criterion). Never the candidate, and — with ``--groups``, a JSON
``{"file.jpg": group}`` — never a page of the candidate's group: a project's
other pages are likely the same utility's bills, and an example from the
same template is not the generalisation being measured. The page is picked
deterministically: the eligible pages sorted, ``(crc32(candidate) + repeat)
% n`` — a rerun picks the same, and the repeats rotate through different
references. A pair with no eligible page runs unguided, noted. Every record
says which page was its example (``reference_image``, ``reference_note``).
``--groups-from-selection <selection.json> --write-groups <groups.json>``
writes the groups a test set's ``selection.json`` implies (each
``pages[].image`` to its ``links[].project_id``) and exits.

``--fail-from-decoys DECOY=CRITERION`` (repeatable; needs
``--references-from-truth``) adds a FAIL example after the PASS one — the
pairing production sends at three images per prompt when the reference
criterion's hint is presence (``analysis.references.box_selection``). It
measures IDENTIFICATION: a look-alike the loop boxes instead of the real
thing (a graph that resembles the monthly usage chart), marked in the truth
file as a decoy. ``DECOY`` is a decoy name; ``CRITERION`` a truth criterion,
exact or a case-insensitive substring of exactly one (unknown or ambiguous is
refused). For every candidate x mapped criterion x repeat the FAIL example
is ONE other page with a box under that decoy name and no group shared with
the candidate — the PASS rule — picked deterministically and rotated across
repeats like the PASS pick but with its own salt, so the two are chosen
independently (the PASS page itself may be picked: a page with the real
chart and a look-alike is good contrast). It is built from that page's FIRST
decoy box exactly as a PASS example is built from a truth box — the
composite (``references.render.composite``) and the crop
(``llm.boxes.example_crop``), with ``--reference-text`` its text — captioned
FAIL ("the outlined thing is NOT <criterion>; do not box it"), and shown
after the PASS example in the ask, refine and verify (the composites in a
``--verify-images composite`` verify). PASS only, with a
``fail_reference_note``, when no page is eligible, the page will not load,
the pair has no PASS example, or the model takes fewer than 3 images per
prompt. ``off`` and unmapped criteria are unchanged. Step 2 below with
``--fail-from-decoys "usage look-alike=usage history"`` is the measurement;
``landed on`` (below) counts how often accepted boxes landed on the decoy.

``--subset`` (``{"file.jpg": ["criterion", ...]}``) asks only those pairs;
an image not listed is skipped. ``--write-failures <file>`` writes, after a
run, the ``--subset`` of pairs whose ``off`` runs hit in under 50% of their
repeats (a run that accepted nothing is a miss) — and of ``absent`` pairs
whose ``off`` runs were CORRECT in under 50% of theirs — and prints how
many: step 1 of the recipe above measures the baseline on everything, step 2
runs the guided configurations only where the baseline fails.

``--verify-images`` (default ``crop``) is what the verify call is shown when
it carries examples (``verify`` and ``all``): ``crop``, the examples' region
crops, as the service does; ``composite``, the same composites the ask is
shown (the reference page with the feature outlined, the composite captions)
— ``llm.boxes.locate_criterion(verify_examples=...)``, which the service never
passes. Refine always sees the crops.

The loop's opt-in placement aids, each defaulting to the container's own
setting (so a bare run measures what production does) and passed to
``llm.boxes.locate_criterion`` / the example builders explicitly:

    --refine-mode grid|marks    CLASSIFIER_LLM_BBOX_REFINE_MODE: marks numbers
                                the OCR lines in the refine window and asks
                                which. The script OCRs each image ONCE
                                (``documents.ocr.get_ocr_engine``, as the
                                service's text layer does) and caches it;
                                with no engine the attempts fall back to the
                                grid and say so.
    --reference-text / --no-…   CLASSIFIER_REFERENCE_BOX_TEXT: each example's
                                caption quotes its region's text, OCR'd as the
                                service does (``analysis.references
                                .region_text``).
    --verify-partial / --no-…   CLASSIFIER_LLM_BBOX_VERIFY_PARTIAL: the verify
                                also answers ``partial``; a rejected partial
                                crop's retry says "same place, larger".
    --verify-min-span F         CLASSIFIER_LLM_BBOX_VERIFY_MIN_SPAN: the
                                verify crop grown to at least F of the page.

The header prints them, ``summary.config`` holds them, and every record
carries them (``refine_mode``, ``reference_text``, ``verify_partial``,
``verify_min_span``); with marks, each configuration's summary adds
``marks_refined_rate`` (of the attempts that refined, how many the marks
pass refined rather than the grid fallback).

``--box-mode reasoned|fast`` (default ``reasoned``; ZT-603 phase 4) is the
loop's own mode, ``options.boxes.mode`` on a criterion — passed to
``llm.boxes.locate_criterion(box_mode=)``. ``fast`` turns the loop's
reasoning off on ``--model``, which needs a ``fast`` block in models.yaml
(else the run exits naming the fast-capable vision entries). It is shown the
examples exactly as ``reasoned`` is (ZT-603 phase 7b, D): every examples
flag (``--reference-image``, ``--references``, ``--references-from-truth``,
``--fail-from-decoys``) and every ``--configs`` (all five by default in
either mode; without an examples flag only ``off`` is measured). A file
meant for ``--gate`` or ``--fit-verify`` needs ``--configs off``: both are
measured on the UNGUIDED loop (the verify calibration is fitted on unguided
readouts, which guided ones then reuse), and they refuse a guided
loop-only record. The header, ``summary.config.box_mode`` and every record
(``box_mode``) say which ran; a fast run's call kinds are ``fast_ask`` /
``fast_refine`` / ``fast_verify`` (labels ``bbox_fast/…``,
``refine_fast/…``, ``refine_marks_fast/…``, ``verify_fast/…``,
``verify_partial_fast/…``).

``--gate REASONED[,…] FAST[,…]`` reads ``--out`` files — of this script
(loop-only) or of ``bin/reference_box_assess.py`` (end to end), never mixed
— and prints whether ``boxes.mode`` fast is shown no worse than reasoned
(API.md § The LLM enforcement loop, "The gate"): it runs no model. Each
positional argument is a side (every record on the REASONED side must have
``box_mode: "reasoned"``, every one on the FAST side ``"fast"``), and a SET
is a position in its comma list (both sides list their sets in the same
order). A CELL is (criterion, the refine mode that ran — a loop-only
record's ``refine_mode``, an end-to-end record's ``refine``); a PAIR is
(set, page, criterion), and a pair on one side only is dropped and counted.
Per cell four checks — hit and wrong box on the pages that have the
feature, right "not found" on the pages that do not, and (end to end only)
error — compare the FAST side's pooled run rate with the REASONED side's:
Δ = fast − reasoned, with one-sided 95% bounds from a paired bootstrap over
the pairs, stratified by set (``GROUNDING_GATE_BOOTSTRAP_DRAWS`` draws from
the fixed seed ``GROUNDING_GATE_BOOTSTRAP_SEED``, so a re-run prints the
same bounds). Against the tolerance δ (``--max-rate-loss``, default
``GROUNDING_GATE_MAX_RATE_LOSS``, 0.05) a check is PASS (the worse side's
bound within δ), FAIL (the better side's bound past δ: shown worse by more
than δ), INCONCLUSIVE (the sets cannot tell) or NOT MEASURED (under
``GROUNDING_GATE_MIN_PAIRS`` pairs with runs on both sides; never gating).
The gate FAILS if any check fails, PASSES if every measured check passes
(and one was measured), and is INCONCLUSIVE otherwise; the exit code is 0
PASS, 1 FAIL, 2 INCONCLUSIVE. Δ and its bounds are rounded to
``_DELTA_DECIMALS`` (12) first, so a loss of exactly δ PASSES, as the rule
says, rather than failing on float noise. An end-to-end run whose
``status`` is not ``ok`` (a unit error, a failed / cancelled / timed-out
job, a missing entry) is ERRORED: left out of the three accuracy rates and
counted in the error rate; a ``size_mismatch`` run is left out of
everything and counted.
Refused before any number: a record without ``box_mode`` (a file from an
older build — it can only be ``--context``), a side holding the other
mode, a file in which one criterion ran under two refine or box modes, a
loop-only record whose ``config`` is not ``off``, files from both tools,
and comma lists of different lengths. Besides the verdict it prints,
never gating: each cell's pairs worse / better (a pair hits when it hits in
at least half its runs — the ``--write-failures`` rule) and mean calls;
per side the model seconds, ``finish_reason: length`` (n/a for the
readout kinds ``fast``, ``resolve`` and ``fast_verify``: a readout is cut by
its ``max_tokens`` on purpose, so it always ends ``length``) and failed
calls per kind, attempt-1 validity, the verify pass rate (accepted of the valid
attempts), bbox null, where wrong boxes landed, the attempts told the model
returned no usable answer (``BOX_ASK_NO_ANSWER`` / ``BOX_REFINE_NO_ANSWER``
/ ``MARKS_NO_ANSWER``) and, loop-only, the unusable answers per kind
(``answers[].ok`` false), the marks fallbacks counted by the sentence they
were formatted from (never the sentence), the error kinds, and — when any
attempt shows the partial check ran (``verify_partial``, or a fast partial
readout's ``verify_partial_error`` / ``verify_partial_readout``) — the
partial-yes rate on rejected attempts and how often a partial-yes reject was
followed by an accepted attempt in the same run. It prints rates, counts,
criterion names and the files' paths, never a record, a page name, a token,
a filled sentence or any model text. ``--context FILE[,…]`` (only with
``--gate``) prints each file's per-cell rates beside the verdict as
"context — not gated": files without ``box_mode`` (the 2026-11-04
``e2e_guided`` runs) are accepted there, and never paired; a loop-only
file's cells are split by ``config`` too (its guided and unguided runs are
never pooled).

``--fit-verify FIT[,…] CHECK[,…] --truth-sets FIT_TRUTH,CHECK_TRUTH`` (ZT-603
phase 5; ``--ground-truth``, default ``zt527``) fits ``models.yaml``
``fast.calibration.verify`` — the box loop's fast verify readout's temperature —
from FAST-side ``--out`` files of either tool (one tool per side; a reasoned
record, a record without ``box_mode`` or a guided loop-only record is refused),
running no model. Each fast attempt whose verify was READ and rated
(``verify_readout`` without ``verify_error``) is labelled from its side's truth
file: 1 when its box is a HIT (the box's centre in one of the criterion's truth
boxes, the gate's own rule), 0 for a miss or any box on an absent pair; a
``size_mismatch`` / errored run, a pair the truth does not name, a refused
verify and a box-less attempt are left out and counted. The temperature is the
``confidence.settings.CALIBRATION_TEMPERATURE_GRID`` value (the rating's grid) with the least
log loss of that label under P(score ≥ ``CLASSIFIER_LLM_BBOX_VERIFY_PASS`` | T) —
the recorded RAW distribution softmaxed at T, the band rule production applies
(``llm.confidence.rate_readout`` under ``llm.boxes._verify_fast_pass()``) — on
FIT's attempts; CHECK's are then reported raw vs calibrated: log loss, ECE (10
bins), Brier, and the band rule's acceptance (right boxes accepted, wrong boxes
rejected). Fit on the first set's loop-only files, check on the holdout's. It
prints counts and rates and the block ``calibration: {verify: {temperature, n,
fitted_on, ground_truth}}`` — never a record, a page, a criterion or a reason.
The records hold the distribution rounded to 4 decimals (a digit rounded to 0 is
read as unseen), so the fit reads what was recorded, not the raw logprobs.

What it prints, per configuration, per criterion and overall:

    attempt-1 valid     how often the FIRST box survived validation. This is
                        the headline number without a truth file: a low one
                        means most of the model's answers are full-frame
                        non-answers, and every localisation costs at least
                        two round trips.
    verify pass         how often a valid box's crop actually showed the
                        feature. A high attempt-1-valid with a low verify pass
                        means the model draws tidy boxes in the wrong place —
                        the worst case, because it looks right until you open
                        the crop.
    accepted            how often the loop ended with a box at all (the
                        accepted-attempt rate).
    hit                 (--truth) how often the accepted box's CENTRE lies
                        inside ANY copy of the criterion — a correct box on
                        the payment slip's copy is correct; IoU alone is too
                        harsh on a thin text line. Over every run, accepted
                        or not.
    false accept        (--truth) accepted and NOT a hit: the loop vouched for
                        the wrong place. The number the verify knob is judged
                        by — a model shown two crops can score resemblance —
                        so CLASSIFIER_REFERENCE_BOX_VERIFY goes on only if
                        this does not rise.
    bbox null           how often the model answered "not visible here" (the
                        loop stops on it).
    IoU / centre error  (--truth) of the accepted box against the best-
                        matching copy (highest IoU, then closest centre;
                        ``truth_copy`` in the JSON is its index); the centre
                        error in grid units (0-1000 per axis).
    landed on           (--truth) for an accepted box that is not a hit, the
                        OTHER criterion or decoy whose box holds its centre
                        (criteria first) — the identification case: the logo
                        asked for, ``text naming the utility`` boxed; the
                        usage chart asked for, a ``usage look-alike`` boxed.
                        Per configuration, per criterion and overall
                        (``landed_on_rates``, a share of the runs), so a
                        FAIL example's effect is read here.
    absent              (--truth with ``absent``) the absent pairs on their
                        own, never in the rates above that need a truth box
                        (hit, false accept, IoU, centre error): ``n``,
                        ``correct_rate`` (no box accepted), ``wrong_accept_
                        rate`` (a box accepted where there is nothing to
                        find), ``bbox_null_rate`` (how often the model said
                        so itself rather than running out of attempts) and
                        ``landed_on_rates`` (where the wrong boxes went — the
                        look-alike decoy, usually). Per configuration, per
                        criterion and overall (``absent`` in each block).
    FAIL example        (--fail-from-decoys) ``fail_example_rate``: of the
                        mapped criterion's runs in a configuration that shows
                        examples, how many carried the FAIL beside the PASS.
    mean attempts       how many rounds an accepted criterion needed.
    detector IoU        with DETECTOR_URL set, mean overlap between the
                        accepted box and the detector's best box for the same
                        label. Under ~0.5 the two sources disagree about what
                        the criterion means, which is a prompt problem, not a
                        geometry one.
    per call kind       calls, mean prompt tokens (each response's ``usage``;
                        "n/a" when the server reports none) and mean seconds
                        of the loop's calls (ask / refine / verify, and the
                        fast kinds) — what the examples cost: each guided
                        call carries 1 + examples images.

Rule of thumb from the plan: if attempt-1 validity is under ~50%, make the
detector the primary source and the LLM loop the fallback.

``--out`` writes ``{"summary", "records"}``; ``summary.config`` carries
``verify_images``. One record per run (image x criterion x configuration x
repeat), with the numbers above per run, and — to say WHY, not just how often:

    verify_images   what a guided verify was shown on this run.
    expected        (--truth) ``present`` (the pair has truth boxes; ``hit``
                    and the rest score it), ``absent`` (``correct`` scores
                    it; ``hit`` is null) or null (no truth for the pair).
    correct         an ``absent`` run only: true when no box was accepted.
                    Null on every other run — a present pair is ``hit``.
    reference_image the page the examples were drawn from — the
                    ``--reference-image``, or ``--references-from-truth``'s
                    page for this repeat; null with stored references or
                    none. ``reference_note`` says why a pair ran unguided.
    fail_reference_image  (--fail-from-decoys) the page the FAIL example came
                    from on this repeat; null for an unmapped criterion or
                    when none was picked. ``fail_reference_note`` says why a
                    mapped pair showed the PASS only (null when the FAIL was
                    there). ``summary.config`` holds ``fail_from_decoys``
                    (``{criterion: decoy}``) and ``max_images_per_prompt``.
    attempt_log     ``[_attempt_entry(a) for a in loc.attempts]`` (``as_dict``,
                    with ``marks_tokens`` copied as ``marks_token_p``) — each attempt's
                    box (``bbox_grid`` / ``bbox_px``, coarse and refined),
                    ``verify_score``, ``verify_reason`` and ``reject`` (the
                    sentence the retry is told), as ``localization.attempts``
                    has them — with the aids on, ``refine_mode``, ``marks``
                    (the chosen mark numbers), ``marks_shown``,
                    ``marks_lines`` (always ``ocr`` here: the script hands
                    the loop each image's OCR lines and no PDF or window
                    tier), ``marks_fallback`` and ``verify_partial`` too;
                    under ``--box-mode fast`` ``mode``, ``verify_readout``,
                    ``verify_partial_readout``, ``verify_error``,
                    ``verify_partial_error`` and ``marks_token_p`` (the fast
                    marks answer's ``marks_tokens``, each token's probability
                    only — the model's words are left out, as every bin tool
                    leaves them; its written text is ``answers[].text``).
    box_mode        the loop's mode (``--box-mode``): reasoned | fast.
    answers         every model request of the run in call order, as the
                    model answered it: ``{kind: ask | refine | verify |
                    fast_ask | fast_refine | fast_verify, attempt, request,
                    bbox (ask / grid refine) | marks (marks refine, label
                    ``refine/marks/…``) | score (verify, plus ``partial``
                    when it answered one) | text (the fast marks refine,
                    label ``refine_marks_fast/…``: its written content, cut
                    to 80 characters) | token (a fast verify readout: the
                    token written, cut to 8), reason, ok}``.
                    ``attempt`` is the loop attempt (from the
                    call label, ``bbox/<criterion>#<n>``), ``request`` the
                    request within it (> 1 is a parse retry). ``score`` is
                    the model's own number, before the loop clamps it. When
                    the answer would not parse (or the request failed) ``ok``
                    is false and ``raw`` holds its content (or the error), cut
                    to 400 characters; a fast marks or verify answer is never
                    "not parsed" for not being JSON. The prompt is never
                    stored — it holds the images.
    example_text    the text the run's example captions quoted (the first
                    example's; null without --reference-text, without text,
                    or in the ``off`` configuration, which shows none).
    call_log        per request: kind, seconds, prompt tokens, ok (HTTP),
                    finish (the response's ``finish_reason``; null on an
                    error).

Process flow position: none — a standalone operator tool. It imports the same
`llm.boxes` loop the pipeline runs, so what it measures is what production
does, not a reimplementation of it. Usage rows are captured in-process (it has
no job and no database): ``usage.ledger.record_call`` is replaced for the run.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import math
import pathlib
import random
import re
import statistics
import string
import sys
import time
import zlib
from collections import Counter
from types import SimpleNamespace
from typing import Any

# The classifier's modules import each other by bare name (the container's
# WORKDIR). Running this from `bin/` needs the parent on the path.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from common.chat import completion  # noqa: E402
from common.detector.client import DetectorUnavailable  # noqa: E402
from common.vision import PageGeometry, Region  # noqa: E402
from common.vision import codec  # noqa: E402

from confidence.settings import CALIBRATION_TEMPERATURE_GRID  # noqa: E402
from detector import client as detector_client  # noqa: E402
from documents.settings import MAX_WORKING_DIMENSION  # noqa: E402
from inference import naming as inference_naming  # noqa: E402
from llm import boxes as llm_boxes  # noqa: E402
from llm import confidence as llm_confidence  # noqa: E402
from config import (  # noqa: E402
    BOX_ASK_NO_ANSWER,
    BOX_MODES,
    BOX_REFINE_NO_ANSWER,
    DEFAULT_BOX_MODE,
    FAST_MARKS_CEILING,
    FAST_MARKS_EMPTY,
    FAST_MARKS_NONE,
    FAST_MARKS_NOT_NUMBERS,
    GROUNDING_DEFAULT_CRITERIA,
    GROUNDING_GATE_BOOTSTRAP_DRAWS,
    GROUNDING_GATE_BOOTSTRAP_SEED,
    GROUNDING_GATE_BOUND,
    GROUNDING_GATE_MAX_RATE_LOSS,
    GROUNDING_GATE_MIN_PAIRS,
    GROUNDING_IMAGE_SUFFIXES,
    LLM_BBOX_GRID,
    LLM_BBOX_MARKS_MAX,
    LLM_BBOX_MAX_ATTEMPTS,
    LLM_BBOX_MAX_AREA,
    LLM_BBOX_MIN_AREA,
    LLM_BBOX_REFINE,
    LLM_BBOX_REFINE_MODE,
    LLM_BBOX_VERIFY_MIN_SPAN,
    LLM_BBOX_VERIFY_PARTIAL,
    LLM_BBOX_VERIFY_PASS,
    MARKS_NO_ANSWER,
    REFERENCE_BOX_TEXT,
)
from llm.prompts import BoxExample  # noqa: E402
from models.registry import get_registry  # noqa: E402
from models.runtime import ModelSpec  # noqa: E402
from models.settings import FAST_VERIFY_CALIBRATION  # noqa: E402
from scoring.settings import FAST_SCORE_OFFSET  # noqa: E402
from usage import ledger  # noqa: E402

# Which of the loop's calls see the examples: (ask, refine, verify).
CONFIGS: dict[str, tuple[bool, bool, bool]] = {
    "off": (False, False, False),
    "ask": (True, False, False),
    "refine": (False, True, False),
    "verify": (False, False, True),
    "all": (True, True, True),
}
# The loop's three steps, in CONFIGS' flag order — what the summary zips with
# a configuration's flags. A fixed tuple, so the zip can never mislabel a step.
LOOP_STEPS: tuple[str, ...] = ("ask", "refine", "verify")
# The loop's call kinds (inference.naming.CALL_KINDS, in its order): the reasoned
# loop's ask / refine / verify and boxes.mode fast's fast_ask / fast_refine /
# fast_verify — what the per-kind call table counts.
_LOOP_KIND_NAMES = frozenset({"ask", "refine", "verify", "fast_ask", "fast_refine", "fast_verify"})
LOOP_KINDS: tuple[str, ...] = tuple(k for k in inference_naming.CALL_KINDS if k in _LOOP_KIND_NAMES)
# The readout kinds (inference.naming.CALL_KINDS): the scoring readout `fast` (one token, or a
# number code's 2-3), a hits answer's continuation readouts `resolve` and the box loop's
# `fast_verify`. A readout is cut by its max_tokens on purpose, so finish_reason "length"
# is how it ends and its finish-length count says nothing — printed n/a, never as the
# truncation signal it is for the other kinds (the count is kept).
_READOUT_KINDS: tuple[str, ...] = ("fast", "resolve", "fast_verify")


def _finish_length(kind: str, count: int) -> str:
    """A kind's ``finish_reason: length`` count as printed (n/a for a readout kind)."""
    return "n/a (readout)" if kind in _READOUT_KINDS else str(count)


def _model(model_id: str | None, box_mode: str = DEFAULT_BOX_MODE) -> ModelSpec:
    """The registry entry ``--model`` names (default: the registry's), or exit.
    ``--box-mode fast`` also needs a ``fast`` block on it."""
    registry = get_registry()
    try:
        spec = registry.check_selectable(model_id) if model_id else registry.default
    except ValueError as exc:
        raise SystemExit(f"--model: {exc}")
    if not spec.vision:
        raise SystemExit(f"--model: {spec.id!r} is text-only; grounding needs a vision model")
    if box_mode == "fast" and spec.fast is None:
        capable = registry.box_fast_ids()
        raise SystemExit(
            f"--model: {spec.id!r} has no fast block in models.yaml; --box-mode fast needs one "
            f"of {', '.join(capable) if capable else 'none (no vision entry has one)'}"
        )
    return spec


# The image suffixes scanned for and the per-fixture default criteria live in
# config.py § Grounding experiment, next to every other classifier constant.


def _repo_fixture_dir() -> pathlib.Path:
    """`unit-tests/classifier/` if this is a checkout, else the cwd."""
    here = pathlib.Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "unit-tests" / "classifier"
        if candidate.is_dir():
            return candidate
    return pathlib.Path.cwd()


def _load_criteria(path: pathlib.Path | None, names: list[str]) -> dict[str, list[str]]:
    """The file → criteria map, from ``--criteria`` or the built-in defaults."""
    if path is None:
        return {name: GROUNDING_DEFAULT_CRITERIA.get(name, []) for name in names}
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return {name: [str(c) for c in data] for name in names}
    if not isinstance(data, dict):
        raise SystemExit(
            f"{path}: expected a JSON object {{filename: [criterion, ...]}} or a "
            "flat list of criteria to apply to every image"
        )
    return {name: [str(c) for c in data.get(name, [])] for name in names}


# One image's truth: {"criteria": {name: [box, ...]}, "decoys": {name: [box,
# ...]}, "absent": [name, ...]} — every part present after _load_truth.
Truth = dict[str, Any]


def _is_box(value) -> bool:
    return (
        isinstance(value, list) and len(value) == 4
        and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value)
    )


def _boxes(path: pathlib.Path, where: str, value) -> list[list[float]]:
    """A truth entry as a list of boxes — ``[box, ...]``, or one bare box."""
    boxes = [value] if _is_box(value) else value
    if not isinstance(boxes, list) or not boxes or not all(_is_box(b) for b in boxes):
        raise SystemExit(
            f"{path}: {where} must be [x1, y1, x2, y2] or a non-empty list of them, "
            f"got {value!r}"
        )
    for box in boxes:
        if box[0] >= box[2] or box[1] >= box[3]:
            raise SystemExit(f"{path}: {where}: {box!r} needs x1 < x2 and y1 < y2")
    return [[float(v) for v in box] for box in boxes]


def _load_truth(path: pathlib.Path) -> dict[str, Truth]:
    """``--truth``: file name → ``{"criteria": {name: [box, ...]}, "decoys":
    {name: [box, ...]}, "absent": [name, ...]}``, every box ``[x1, y1, x2,
    y2]`` in original upright pixels (a bare box for a list of one). Every
    real copy of a criterion is one of its boxes; decoys are never asked —
    they name where a missed box landed, and with ``--fail-from-decoys``
    become FAIL examples; ``absent`` names criteria that are NOT on the page,
    asked anyway and scored right when no box is accepted.

    ``decoys`` and ``absent`` are optional (each image comes back with all
    three parts); ``criteria`` may be left out only when ``absent`` is given.
    ``absent`` is a list of non-empty names, repeats collapsed in order. A
    name in two parts — a criterion that is also a decoy, or absent and
    boxed — is refused: a feature is either on the page or not."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SystemExit(
            f"{path}: expected {{filename: {{\"criteria\": {{name: [box, ...]}}, "
            "\"decoys\": {name: [box, ...]}, \"absent\": [name, ...]}}"
        )
    truth: dict[str, Truth] = {}
    for image, entry in data.items():
        shape = (
            f"{path}: {image!r} must be {{\"criteria\": {{...}}, \"decoys\": {{...}}, "
            "\"absent\": [...]}} (decoys optional; criteria optional with absent)"
        )
        if not isinstance(entry, dict) or set(entry) - {"criteria", "decoys", "absent"}:
            raise SystemExit(shape)
        if not isinstance(entry.get("criteria", {} if "absent" in entry else None), dict):
            raise SystemExit(shape)
        if not isinstance(entry.get("decoys", {}), dict):
            raise SystemExit(shape)
        absent = entry.get("absent", [])
        if not isinstance(absent, list) or not all(
            isinstance(name, str) and name.strip() for name in absent
        ):
            raise SystemExit(
                f"{path}: {image!r} / absent must be a list of criterion names, got {absent!r}"
            )
        truth[image] = {
            part: {name: _boxes(path, f"{image!r} / {part} / {name!r}", value)
                   for name, value in (entry.get(part) or {}).items()}
            for part in ("criteria", "decoys")
        }
        truth[image]["absent"] = list(dict.fromkeys(absent))
        both = set(truth[image]["criteria"]) & set(truth[image]["decoys"])
        if both:
            raise SystemExit(f"{path}: {image!r}: {sorted(both)} is both a criterion and a decoy")
        for part, what in (("criteria", "a criterion with boxes"), ("decoys", "a decoy")):
            both = set(truth[image]["absent"]) & set(truth[image][part])
            if both:
                raise SystemExit(
                    f"{path}: {image!r}: {sorted(both)} is both absent and {what} — a "
                    "feature is either on the page (boxed) or not (absent)"
                )
    return truth


def _images(directory: pathlib.Path) -> list[pathlib.Path]:
    found = sorted(
        p for p in directory.rglob("*") if p.suffix.lower() in GROUNDING_IMAGE_SUFFIXES
    )
    if not found:
        raise SystemExit(f"{directory}: no .jpg/.jpeg/.png files found")
    return found


def _load(path: pathlib.Path):
    """``(original_bgr, working_bgr, PageGeometry)`` for one image file.

    The same preparation the pipeline does: the model sees a ≤1000-px working
    copy, the verify crop comes out of the original, and the geometry is what
    turns the 0-1000 grid into original pixels.
    """
    import cv2

    original = cv2.imread(str(path))
    if original is None:
        return None, None, None
    height, width = original.shape[:2]
    working = original
    if max(height, width) > MAX_WORKING_DIMENSION:
        scale = MAX_WORKING_DIMENSION / max(height, width)
        working = cv2.resize(
            original, (int(width * scale), int(height * scale)),
            interpolation=cv2.INTER_AREA,
        )
    geometry = PageGeometry(
        page=0, width=width, height=height,
        working_scale=working.shape[1] / width,
    )
    return original, working, geometry


async def _detector_boxes(working, labels: list[str], geometry: PageGeometry):
    """The detector's boxes for the same labels, or ``{}`` when it is off."""
    if not detector_client.is_configured() or not labels:
        return {}
    try:
        return await detector_client.detect_page(working, labels, geometry)
    except DetectorUnavailable as exc:
        print(f"    detector unavailable: {exc}", file=sys.stderr)
        return {}


# ---------------------------------------------------------------------------
# The examples
# ---------------------------------------------------------------------------


def _image_examples(
    path: pathlib.Path,
    criteria: dict[str, list[list[float]]],
    *,
    with_text: bool = False,
    verdict: str = "PASS",
) -> dict[str, tuple[list[BoxExample], list[BoxExample]]]:
    """``--reference-image``: per criterion, ``(ask, crops)`` — one example
    built from the FIRST box listed for it (list the primary copy first), as
    production would show it: the composite drawn by
    ``references.render.composite`` (the caller's ``manual`` stroke), the
    crop cut by ``llm.boxes.example_crop`` — and, ``with_text``
    (``--reference-text``), the box's text, OCR'd by
    ``analysis.references.region_text`` exactly as a job reads a stored
    reference's (None when there is no engine or no text).

    ``verdict`` is ``PASS`` for a truth box. ``FAIL`` is ``--fail-from-decoys``:
    the boxes are a DECOY's (a look-alike), still labelled with the
    criterion, so the captions say "the outlined thing is NOT <criterion>; do
    not box it" (composite) / "a crop of something that is NOT <criterion>"
    (crop) — the FAIL example production shows beside a PASS one at three
    images per prompt (``analysis.references.box_selection``)."""
    from references.render import composite

    original, working, geometry = _load(path)
    if original is None:
        raise SystemExit(f"--reference-image: {path} is unreadable")
    out: dict[str, tuple[list[BoxExample], list[BoxExample]]] = {}
    for criterion, copies in criteria.items():
        x1, y1, x2, y2 = copies[0]
        region = Region(page=0, kind="box", points=[(x1, y1), (x2, y2)], label=criterion,
                        source="manual")
        drawn = base64.b64encode(composite(working, geometry, [region])).decode("ascii")
        crop = codec.encode_image_to_base64(llm_boxes.example_crop(original, [x1, y1, x2, y2]))
        text = _box_text(original, [x1, y1, x2, y2]) if with_text else None
        if with_text:
            print(f"    example text {path.name} / {criterion} ({verdict}): {text!r}")
        out[criterion] = (
            [BoxExample(criterion=criterion, verdict=verdict, image_b64=drawn, text=text)],
            [BoxExample(criterion=criterion, verdict=verdict, image_b64=crop, crop=True,
                        text=text)],
        )
    return out


def _box_text(original, box: list[float]) -> str | None:
    """``--reference-text``: what the text inside ``box`` (original pixels)
    says, as the service's caption would quote it — or None (no engine, no
    text, an OCR error: an example is shown without its sentence, never
    fatal)."""
    from analysis.references import region_text
    from documents.ocr import get_ocr_engine

    try:
        return region_text(original, box, get_ocr_engine())
    except Exception as exc:  # noqa: BLE001 — as JobReferences.text_of
        print(f"    region text failed: {exc}", file=sys.stderr)
        return None


# ``--refine-mode marks``: each image's OCR lines (``TextLayer.lines``' shape,
# original pixels), recognised once per run.
_OCR_LINES: dict[str, list[dict] | None] = {}


def _ocr_lines(path: pathlib.Path, original) -> list[dict] | None:
    """The image's OCR text lines, as the service's text layer holds them for
    a photo (``recognize_text_layer`` → ``engine.recognize(page)``): one pass
    per image, cached. None when no OCR engine is available — the marks
    refine then falls back to the grid, and each attempt records why."""
    key = str(path.resolve())
    if key not in _OCR_LINES:
        from documents.ocr import get_ocr_engine

        engine = get_ocr_engine()
        if engine is None:
            print(f"    {path.name}: no OCR engine — the marks refine will fall back to the grid",
                  file=sys.stderr)
            _OCR_LINES[key] = None
        else:
            t0 = time.monotonic()
            _OCR_LINES[key] = list(engine.recognize(original).lines)
            print(f"    OCR: {len(_OCR_LINES[key])} line(s) in {time.monotonic() - t0:.1f}s")
    return _OCR_LINES[key]


def _measured_answer() -> dict:
    """The answer every measured criterion is: the rating at its default bands (the tool
    measures ratings — llm_answers.resolve(None))."""
    from llm import answers as llm_answers

    return llm_answers.resolve(None, criterion_type="llm")


def _stored_examples(reference_ids: list[str]) -> tuple[dict[str, list[dict]], set[str]]:
    """``--references``: every usable example in those stored references that FITS the
    measured rating (``references.model.fit`` — a stored hits / label / value answer is
    skipped, named, as a job skips it), by folded criterion name, in the shape a job's plan
    carries (``references.resolve._example``, re-judged under the rating's default bands as a
    job's guide re-judges it — ``analysis.references.rejudged``) — read from ``record.json``
    under CLASSIFIER_REFERENCE_DIR, no database — and the file names their pages were saved
    from, so no page is measured against itself."""
    from analysis.references import rejudged
    from references.model import RECORD_FILE, Reference, fit, is_reference_id
    from references.resolve import _example
    from references.store import reference_files

    answer = _measured_answer()
    by_name: dict[str, list[dict]] = {}
    pages: set[str] = set()
    for rid in reference_ids:
        if not is_reference_id(rid):
            raise SystemExit(f"--references: {rid!r} is not a reference id")
        record = reference_files.read_json(rid, RECORD_FILE)
        if record is None:
            raise SystemExit(f"--references: {rid} has no {RECORD_FILE} under the reference dir")
        if (record.get("page") or {}).get("filename"):
            pages.add(record["page"]["filename"])
        ref = Reference(id=rid, status="ready", source_kind="document",
                        created_at="", updated_at="", record=record)
        for name, entry in (record.get("criteria") or {}).items():
            if not entry.get("usable"):
                continue
            why = fit(entry, answer)
            if why is not None:
                print(f"  --references: {rid} {name!r} skipped — {why}")
                continue
            by_name.setdefault(name.casefold().strip(), []).append(
                rejudged(_example(ref, name, entry), answer))
    return by_name, pages


async def _stored_guide(
    label: str, by_name: dict[str, list[dict]], spec: ModelSpec, *, with_text: bool = False,
) -> tuple[list[BoxExample], list[BoxExample]]:
    """One criterion's ``(ask, crops)`` from stored references, chosen and
    loaded exactly as a job's ``box_examples`` does (``with_text`` is
    ``--reference-text``)."""
    from analysis.references import CriterionGuide, JobReferences

    examples = by_name.get(label.casefold().strip(), [])
    guide = CriterionGuide(label, "explicit", {}, examples, answer=_measured_answer())
    box_guide = await JobReferences(plan={}).box_examples(guide, spec, with_text=with_text)
    if box_guide.note:
        print(f"    {label}: {box_guide.note}")
    return box_guide.ask, box_guide.crops


# ``--references-from-truth``: the example for (candidate, criterion, repeat).
# The note a pair gets when no page can serve as its example.
NO_TRUTH_REFERENCE = (
    "no other page in --truth has a box for this criterion outside the candidate's group "
    "— run unguided"
)


def _truth_reference(
    candidate: str,
    label: str,
    repeat: int,
    truth: dict[str, Truth],
    groups: dict[str, frozenset[str]],
    available: set[str],
) -> str | None:
    """``--references-from-truth``: the ONE other page that is ``candidate``'s
    example for ``label`` on this ``repeat``, or None when no page qualifies.

    Eligible: a page of the truth file with a box for ``label``, present
    under ``--images``, neither the candidate nor in a group it shares
    (``--groups``; a page with no group shares none). A page where ``label``
    is ``absent`` has no box for it and is never eligible — a PASS example
    is always a real copy. Picked
    deterministically — the eligible pages sorted, then ``(crc32(candidate) +
    repeat) % n`` — so a rerun picks the same page and the repeats rotate
    through different references (each repeat is a different example, not
    the same one five times)."""
    mine = groups.get(candidate, frozenset())
    eligible = sorted(
        name for name, entry in truth.items()
        if name != candidate and name in available and entry["criteria"].get(label)
        and label not in entry.get("absent", ())
        and not mine & groups.get(name, frozenset())
    )
    if not eligible:
        return None
    return eligible[(zlib.crc32(candidate.encode("utf-8")) + repeat) % len(eligible)]


# ``--fail-from-decoys``: the FAIL example beside the PASS one. The notes a
# pair gets when it is shown the PASS example only.
NO_FAIL_REFERENCE = (
    "no other page in --truth has a {decoy!r} decoy box outside the candidate's group — "
    "PASS only"
)
FAIL_NEEDS_PASS = "no PASS example for this pair — a FAIL is only shown beside one"
FAIL_NEEDS_ROOM = (
    "--model {model} takes {images} image(s) per prompt; PASS + FAIL + the candidate need 3 "
    "— PASS only"
)


def _fail_map(specs: list[str], truth: dict[str, Truth]) -> dict[str, str]:
    """``--fail-from-decoys DECOY=CRITERION`` (repeatable) → ``{criterion:
    decoy}``.

    ``DECOY`` is a decoy name in the truth file (exact, else the one name
    equal to it ignoring case). ``CRITERION`` names a truth criterion:
    exactly, else the one criterion equal to it ignoring case, else the ONE
    criterion containing it ignoring case — so a long criterion need not be
    pasted (``"usage look-alike=usage history"``). The criteria are every
    name the truth file asks — boxed or ``absent`` — since a FAIL example of
    a look-alike is what stops a wrong box on a page without the feature.
    Unknown, ambiguous, or a criterion mapped twice (it has one FAIL slot) is
    refused, naming what there is to choose from."""
    decoys = sorted({d for entry in truth.values() for d in entry["decoys"]})
    criteria = sorted({
        c for entry in truth.values() for c in [*entry["criteria"], *entry.get("absent", ())]
    })

    def one(value: str, names: list[str], *, substring: bool) -> list[str]:
        if value in names:
            return [value]
        folded = [n for n in names if n.casefold() == value.casefold()]
        if folded or not substring:
            return folded
        return [n for n in names if value.casefold() in n.casefold()]

    out: dict[str, str] = {}
    for spec in specs:
        decoy, sep, wanted = (part.strip() for part in spec.partition("="))
        if not sep or not decoy or not wanted:
            raise SystemExit(f"--fail-from-decoys {spec!r}: expected DECOY=CRITERION")
        found = one(decoy, decoys, substring=False)
        if not found:
            raise SystemExit(
                f"--fail-from-decoys {spec!r}: no decoy named {decoy!r} in --truth "
                f"(decoys: {', '.join(map(repr, decoys)) or 'none'})"
            )
        matches = one(wanted, criteria, substring=True)
        if not matches:
            raise SystemExit(
                f"--fail-from-decoys {spec!r}: {wanted!r} matches no criterion in --truth "
                f"(criteria: {', '.join(map(repr, criteria)) or 'none'})"
            )
        if len(matches) > 1:
            raise SystemExit(
                f"--fail-from-decoys {spec!r}: {wanted!r} is ambiguous — it matches "
                f"{', '.join(map(repr, matches))}; give more of the criterion's name"
            )
        criterion = matches[0]
        if criterion in out:
            raise SystemExit(
                f"--fail-from-decoys {spec!r}: {criterion!r} is already mapped to decoy "
                f"{out[criterion]!r} — a criterion has one FAIL example"
            )
        out[criterion] = found[0]
    return out


def _truth_fail_reference(
    candidate: str,
    decoy: str,
    repeat: int,
    truth: dict[str, Truth],
    groups: dict[str, frozenset[str]],
    available: set[str],
) -> str | None:
    """``--fail-from-decoys``: the ONE other page whose first ``decoy`` box is
    ``candidate``'s FAIL example on this ``repeat``, or None when no page
    qualifies.

    Eligible as ``_truth_reference``'s PASS pick is — present under
    ``--images``, not the candidate, no group shared with it (``--groups``) —
    but with a box under the DECOY name. The PASS reference's own page is
    allowed: a page with the real feature AND a look-alike is good contrast.
    Picked deterministically and rotated across repeats like the PASS pick,
    with its own salt (the decoy name), so the FAIL page is chosen
    independently of the PASS page."""
    mine = groups.get(candidate, frozenset())
    eligible = sorted(
        name for name, entry in truth.items()
        if name != candidate and name in available and entry["decoys"].get(decoy)
        and not mine & groups.get(name, frozenset())
    )
    if not eligible:
        return None
    salt = f"fail:{decoy}:{candidate}".encode("utf-8")
    return eligible[(zlib.crc32(salt) + repeat) % len(eligible)]


def _load_groups(path: pathlib.Path) -> dict[str, frozenset[str]]:
    """``--groups``: file name → its group, as ``{name: group}`` — a string or
    number, or a list for a page in several (it then shares a group with
    every page in any of them). A page that is not listed is in no group:
    only itself is excluded as its own reference."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SystemExit(f"{path}: expected {{filename: group}}")
    groups: dict[str, frozenset[str]] = {}
    for name, group in data.items():
        values = group if isinstance(group, list) else [group]
        if not values or not all(isinstance(v, (str, int)) and not isinstance(v, bool)
                                 for v in values):
            raise SystemExit(f"{path}: {name!r}: a group is a string, a number or a list of them")
        groups[name] = frozenset(str(v) for v in values)
    return groups


def _groups_from_selection(path: pathlib.Path) -> dict[str, object]:
    """``--groups-from-selection``: the ``--groups`` mapping a test set's
    ``selection.json`` implies — each ``pages[].image`` → the project id of
    its ``links[].project_id`` (a sorted list when it links to several). A
    project's pages are likely the same utility's bills, so a page is never
    another's example within one project. Ids only: nothing else is read."""
    data = json.loads(path.read_text(encoding="utf-8"))
    pages = data.get("pages") if isinstance(data, dict) else None
    if not isinstance(pages, list):
        raise SystemExit(f"{path}: expected {{\"pages\": [{{\"image\", \"links\": [...]}}, ...]}}")
    groups: dict[str, object] = {}
    for page in pages:
        image = page.get("image") if isinstance(page, dict) else None
        if not isinstance(image, str):
            raise SystemExit(f"{path}: a page without an 'image' file name")
        ids = sorted({link.get("project_id") for link in page.get("links") or []
                      if isinstance(link, dict) and link.get("project_id") is not None})
        if ids:
            groups[image] = ids[0] if len(ids) == 1 else ids
    return groups


def _load_subset(path: pathlib.Path) -> dict[str, list[str]]:
    """``--subset`` (and what ``--write-failures`` writes): file name → the
    criteria to ask on it."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not all(
        isinstance(v, list) and all(isinstance(c, str) for c in v) for v in data.values()
    ):
        raise SystemExit(f"{path}: expected {{filename: [criterion, ...]}}")
    return data


# A pair whose baseline (``off``) hit rate is under this goes to
# ``--write-failures`` — the pairs the guided configurations are run on next.
FAILURE_HIT_RATE = 0.5


def _failures(records: list[dict]) -> tuple[dict[str, list[str]], int]:
    """``--write-failures``: the ``--subset`` of pairs whose ``off`` runs hit
    in under FAILURE_HIT_RATE of their repeats (a run that accepted nothing
    is a miss) — and of ``absent`` pairs whose ``off`` runs were CORRECT (no
    box accepted) in under FAILURE_HIT_RATE of theirs — in run order, and how
    many pairs were measured. Pairs with no truth at all are not measured."""
    runs: dict[tuple[str, str], list[bool]] = {}
    for r in records:
        if r["config"] != "off":
            continue
        if r.get("expected") == "absent":
            good = bool(r["correct"])
        elif r["hit"] is not None:
            good = bool(r["hit"])
        else:
            continue
        runs.setdefault((r["image"], r["criterion"]), []).append(good)
    failing: dict[str, list[str]] = {}
    for (image, criterion), good in runs.items():
        if _rate(good) < FAILURE_HIT_RATE:
            failing.setdefault(image, []).append(criterion)
    return failing, len(runs)


# ---------------------------------------------------------------------------
# Scoring one run against the truth
# ---------------------------------------------------------------------------


def _centre(box: list[float]) -> tuple[float, float]:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _inside(point: tuple[float, float], box: list[float]) -> bool:
    return box[0] <= point[0] <= box[2] and box[1] <= point[1] <= box[3]


def _iou(a: list[float], b: list[float]) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def _against_truth(
    accepted: list[float] | None,
    label: str,
    truth: Truth,
    geometry: PageGeometry,
) -> dict:
    """``{expected, correct, hit, truth_copy, iou, center_error_grid,
    landed_on}`` for one run. ``expected`` is ``present`` when this image has
    truth boxes for ``label``, ``absent`` when its truth lists ``label`` as
    absent, and None (every other key None too) when it has neither. An
    unaccepted present run is not a hit and has no IoU.

    A HIT is the accepted box's centre inside ANY copy of the criterion (a
    bill repeats its logo, amount and account number on the payment slip, and
    a correct box on any of them is correct). IoU and the centre error (grid
    units) are against the best-matching copy — the highest IoU, the closest
    centre on a tie — and ``truth_copy`` is its index. ``landed_on`` names,
    for a miss, the OTHER criterion or decoy with a box holding the centre
    (criteria first, then decoys; None when it landed on nothing listed).

    An ABSENT run has no copy to hit: ``correct`` is True when nothing was
    accepted (``bbox: null``, or every attempt rejected) and False when a box
    was — that box is wrong by definition, and ``landed_on`` names what it
    landed on, the same way. ``hit`` and the copy keys stay None, so an
    absent run can never reach a hit rate; ``correct`` is None on a present
    run."""
    if label in truth.get("absent", ()):
        return _scored("absent", correct=accepted is None,
                       landed_on=None if accepted is None else _landed_on(accepted, label, truth))
    copies = truth["criteria"].get(label)
    if not copies:
        return _scored(None)
    if accepted is None:
        return _scored("present", hit=False)
    centre = _centre(accepted)

    def error(box: list[float]) -> float:
        tx, ty = _centre(box)
        return math.hypot(
            (centre[0] - tx) / geometry.width * LLM_BBOX_GRID,
            (centre[1] - ty) / geometry.height * LLM_BBOX_GRID,
        )

    best = max(range(len(copies)), key=lambda i: (_iou(accepted, copies[i]), -error(copies[i])))
    hit = any(_inside(centre, box) for box in copies)
    return _scored("present", hit=hit, truth_copy=best,
                   iou=round(_iou(accepted, copies[best]), 4),
                   center_error_grid=round(error(copies[best]), 1),
                   landed_on=None if hit else _landed_on(accepted, label, truth))


def _scored(expected: str | None, *, correct: bool | None = None, hit: bool | None = None,
            truth_copy: int | None = None, iou: float | None = None,
            center_error_grid: float | None = None, landed_on: str | None = None) -> dict:
    """One run's truth keys, always all of them, in one order."""
    return {"expected": expected, "correct": correct, "hit": hit, "truth_copy": truth_copy,
            "iou": iou, "center_error_grid": center_error_grid, "landed_on": landed_on}


def _landed_on(accepted: list[float], label: str, truth: Truth) -> str | None:
    """The OTHER criterion or decoy whose box holds ``accepted``'s centre —
    criteria first, then decoys — or None when it landed on nothing listed."""
    centre = _centre(accepted)
    others = [(name, boxes) for name, boxes in truth["criteria"].items() if name != label]
    others += list(truth["decoys"].items())
    return next(
        (name for name, boxes in others if any(_inside(centre, b) for b in boxes)), None,
    )


# The loop's call labels (llm.boxes._LABELS): "bbox/<criterion>#<attempt>",
# "refine/…" (the marks refine: "refine/marks/…"), "verify/…"; under
# boxes.mode fast "bbox_fast/…", "refine_fast/…", "refine_marks_fast/…",
# "verify_fast/…", "verify_partial_fast/…".
_LABEL = re.compile(r"^(?:bbox|refine|verify)(?:_marks|_partial)?(?:_fast)?/.*#(\d+)$")
_MARKS_LABEL = "refine/marks/"
_FAST_MARKS_LABEL = "refine_marks_fast/"
# A fast answer as an answers[] row keeps: the marks' written content up to
# _MARKS_TEXT_CHARS, the verify readout's written token up to _TOKEN_CHARS.
_MARKS_TEXT_CHARS = 80
_TOKEN_CHARS = 8


class _CallLog:
    """Every model request the loop makes, as ``inference.transport._post`` reports it to
    ``usage.ledger.record_call``: its kind, seconds, prompt tokens and
    ``finish_reason`` (``rows``), and what the model answered (``answers``).
    Installed in place of the usage writer for the run — the script has no
    job and no database pool, and the per-call cost is one of the numbers it
    reports. The prompt is never kept: it holds the images."""

    def __init__(self) -> None:
        self.rows: list[dict] = []
        self.answers: list[dict] = []

    async def record(self, **fields) -> None:
        counts = fields.get("counts") or {}
        self.rows.append({
            "kind": fields.get("kind"),
            "seconds": round(float(fields.get("seconds") or 0.0), 3),
            "prompt_tokens": counts.get("prompt"),
            "ok": fields.get("error") is None,
            "finish": _finish(fields.get("data")) if fields.get("error") is None else None,
        })
        self.answers.append(_answer(fields))


def _attempt_entry(attempt: Any) -> dict:
    """One ``attempt_log`` entry: the attempt's record (``as_dict``), its fast marks
    answer's ``marks_tokens`` — the model's written words — copied as ``marks_token_p``,
    each token's probability only (every bin tool's rule; the written text this file
    keeps is ``answers[].text``)."""
    entry = attempt.as_dict()
    tokens = entry.pop("marks_tokens", None)
    if tokens is not None:
        entry["marks_token_p"] = [t.get("p") for t in tokens if isinstance(t, dict)]
    return entry


def _choice(data) -> dict:
    """``data``'s first choice, or ``{}`` — never raises."""
    choices = data.get("choices") if isinstance(data, dict) else None
    first = choices[0] if isinstance(choices, list) and choices else None
    return first if isinstance(first, dict) else {}


def _finish(data) -> str | None:
    """A response's ``finish_reason`` (None when it has none)."""
    reason = _choice(data).get("finish_reason")
    return reason if isinstance(reason, str) else None


def _content(data) -> str | None:
    """A response's ``choices[0].message.content`` when it is a string."""
    message = _choice(data).get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return content if isinstance(content, str) else None


def _answer(fields: dict) -> dict:
    """One request's answer: parsed the way ``inference.calling`` parses it
    (``common.chat.completion.parse_content``), else its raw content — or the error — cut to 400
    characters. A fast marks call (``refine_marks_fast/``) keeps its written
    content (``text``, 80 characters) and a fast verify readout
    (``fast_verify``) its written token (``token``, 8): neither is JSON, and
    neither is "not parsed" for it. Never raises: a record must not cost the
    run."""
    kind = fields.get("kind")
    label = fields.get("label") or ""
    match = _LABEL.match(label)
    out: dict = {
        "kind": kind,
        "attempt": int(match.group(1)) if match else None,
        "request": fields.get("attempt"),
    }
    data, error = fields.get("data"), fields.get("error")
    if kind == "fast_verify" or label.startswith(_FAST_MARKS_LABEL):
        written = _content(data) if error is None else None
        if written is None:
            raw = str(error) if error is not None else json.dumps(data)[:400]
            return {**out, "reason": None, "ok": False, "raw": str(raw)[:400]}
        if kind == "fast_verify":
            return {**out, "token": written[:_TOKEN_CHARS], "reason": None, "ok": True}
        return {**out, "text": written[:_MARKS_TEXT_CHARS], "reason": None, "ok": True}
    try:
        parsed = completion.parse_content(data)
    except Exception:  # noqa: BLE001 — the raw text is the evidence
        parsed = None
    if parsed is None:
        try:
            raw = data["choices"][0]["message"].get("content")
        except Exception:  # noqa: BLE001
            raw = None
        if raw is None:
            raw = str(error) if error is not None else json.dumps(data)[:400]
        return {**out, "reason": None, "ok": False, "raw": str(raw)[:400]}
    if kind == "verify":
        out["score"] = parsed.get("score")
        if "partial" in parsed:
            out["partial"] = parsed.get("partial")
    elif (fields.get("label") or "").startswith(_MARKS_LABEL):
        out["marks"] = parsed.get("marks")
    else:
        out["bbox"] = parsed.get("bbox")
    reason = parsed.get("reason")
    return {**out, "reason": None if reason is None else str(reason)[:400], "ok": True}


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------


async def run(args) -> dict:
    directory = pathlib.Path(args.images).resolve()
    paths = _images(directory)
    truth = _load_truth(pathlib.Path(args.truth).resolve()) if args.truth else {}
    if truth:
        if args.criteria:
            print("--truth given: the criteria asked are the truth file's; --criteria is ignored")
        # The criteria are asked, and so are the absent ones (the right answer
        # there is no box); decoys only name where a miss landed.
        criteria_map = {
            p.name: [*(truth.get(p.name) or {}).get("criteria", {}),
                     *(truth.get(p.name) or {}).get("absent", [])]
            for p in paths
        }
    else:
        criteria_map = _load_criteria(
            pathlib.Path(args.criteria).resolve() if args.criteria else None,
            [p.name for p in paths],
        )
    if args.subset:
        # Only the listed pairs; an image not listed is skipped.
        subset = _load_subset(pathlib.Path(args.subset).resolve())
        wanted = sum(len(set(v)) for v in subset.values())
        criteria_map = {
            name: [c for c in labels if c in set(subset.get(name, []))]
            for name, labels in criteria_map.items()
        }
        kept = sum(len(v) for v in criteria_map.values())
        print(f"subset  : {kept} of the {wanted} pair(s) in {args.subset} found among the "
              "images and their criteria")

    box_mode = args.box_mode
    if box_mode not in BOX_MODES:
        raise SystemExit(f"--box-mode: {box_mode!r}; choose from {', '.join(BOX_MODES)}")
    spec = _model(args.model, box_mode)
    if args.configs is None:
        args.configs = ",".join(CONFIGS)
    configs = [c.strip() for c in args.configs.split(",") if c.strip()]
    unknown = [c for c in configs if c not in CONFIGS]
    if unknown or not configs:
        raise SystemExit(f"--configs: unknown {unknown}; choose from {', '.join(CONFIGS)}")

    reference_path = (
        pathlib.Path(args.reference_image).resolve() if args.reference_image else None
    )
    image_examples: dict[str, tuple[list[BoxExample], list[BoxExample]]] = {}
    stored: dict[str, list[dict]] = {}
    stored_pages: set[str] = set()
    if sum(bool(x) for x in (reference_path, args.references, args.references_from_truth)) > 1:
        raise SystemExit(
            "give one of --reference-image, --references, --references-from-truth"
        )
    if args.references_from_truth and not truth:
        raise SystemExit("--references-from-truth draws its examples from --truth: give one")
    if args.groups and not args.references_from_truth:
        raise SystemExit("--groups only says which pages may not be each other's example: "
                         "it needs --references-from-truth")
    if args.write_failures and not truth:
        raise SystemExit("--write-failures needs --truth: a failure is a missed hit")
    if args.fail_from_decoys and not args.references_from_truth:
        raise SystemExit("--fail-from-decoys adds a FAIL example beside the PASS one "
                         "--references-from-truth picks: it needs --references-from-truth")
    # {criterion: decoy}: which criteria get a FAIL example, from which decoy.
    fail_map = _fail_map(args.fail_from_decoys, truth) if args.fail_from_decoys else {}
    fail_room = spec.max_images_per_prompt >= 3
    groups = _load_groups(pathlib.Path(args.groups).resolve()) if args.groups else {}
    by_name = {p.name: p for p in paths}
    truth_examples: dict[tuple[str, str], tuple[list[BoxExample], list[BoxExample]] | None] = {}
    fail_examples: dict[tuple[str, str, str], tuple[list[BoxExample], list[BoxExample]] | None] = {}
    if reference_path is not None:
        if not (truth.get(reference_path.name) or {}).get("criteria"):
            raise SystemExit(
                f"--reference-image: {reference_path.name} has no truth boxes in --truth — "
                "they are what the examples are drawn from"
            )
        if spec.max_images_per_prompt < 2:
            raise SystemExit(f"--model {spec.id} takes 1 image per prompt: no room for an example")
        image_examples = _image_examples(reference_path,
                                         truth[reference_path.name]["criteria"],
                                         with_text=args.reference_text)
    elif args.references:
        stored, stored_pages = _stored_examples(args.references)
    elif args.references_from_truth and spec.max_images_per_prompt < 2:
        raise SystemExit(f"--model {spec.id} takes 1 image per prompt: no room for an example")
    examples_given = bool(image_examples or stored or args.references_from_truth)
    if not examples_given and configs != ["off"]:
        print("no --reference-image / --references / --references-from-truth: only the "
              "'off' configuration is measured")
        configs = ["off"]
    if args.write_failures and "off" not in configs:
        raise SystemExit("--write-failures reads the 'off' runs: include off in --configs")

    def truth_example(
        page: str, label: str
    ) -> tuple[list[BoxExample], list[BoxExample]] | None:
        """``page``'s example for ``label`` (its first box), built once per
        (page, criterion) as ``--reference-image`` builds it; None when the
        page will not load (the pair then runs unguided — never fatal)."""
        key = (page, label)
        if key not in truth_examples:
            try:
                truth_examples[key] = _image_examples(
                    by_name[page], {label: truth[page]["criteria"][label]},
                    with_text=args.reference_text,
                )[label]
            except SystemExit as exc:   # _image_examples: "unreadable"
                print(f"    {exc}", file=sys.stderr)
                truth_examples[key] = None
        return truth_examples[key]

    def fail_example(
        page: str, label: str, decoy: str
    ) -> tuple[list[BoxExample], list[BoxExample]] | None:
        """``page``'s FAIL example for ``label``: its FIRST ``decoy`` box,
        built once per (page, criterion, decoy) exactly as a PASS example is
        built from a truth box, captioned FAIL; None when the page will not
        load (the pair then shows the PASS only — never fatal)."""
        key = (page, label, decoy)
        if key not in fail_examples:
            try:
                fail_examples[key] = _image_examples(
                    by_name[page], {label: truth[page]["decoys"][decoy]},
                    with_text=args.reference_text, verdict="FAIL",
                )[label]
            except SystemExit as exc:   # _image_examples: "unreadable"
                print(f"    {exc}", file=sys.stderr)
                fail_examples[key] = None
        return fail_examples[key]

    print(f"model   : {spec.id} ({spec.served_name}) at {spec.url}")
    print(f"detector: {'on — ' + str(detector_client.status()['url_host']) if detector_client.is_configured() else 'off'}")
    print(f"loop    : box mode {box_mode}, {args.attempts} attempt(s), "
          f"verify >= {LLM_BBOX_VERIFY_PASS}, "
          f"area {LLM_BBOX_MIN_AREA:.3%}-{LLM_BBOX_MAX_AREA:.0%}, refine {LLM_BBOX_REFINE}")
    if args.references_from_truth:
        excluded = (f"outside its group (--groups {args.groups}, {len(groups)} page(s) "
                    "grouped)" if args.groups else "other than itself (no --groups)")
        print(f"examples: from --truth: one other page per candidate x criterion x repeat, "
              f"{excluded}")
    else:
        print(f"examples: {reference_path.name if reference_path else (', '.join(args.references) if args.references else 'none')}")
    for criterion, decoy in fail_map.items():
        print(f"fail    : {criterion!r} also shown a FAIL example — the first {decoy!r} decoy box "
              "of one other page per candidate x repeat, same group rule, own rotation")
    if fail_map and not fail_room:
        print(f"fail    : --model {spec.id} takes {spec.max_images_per_prompt} image(s) per "
              "prompt; PASS + FAIL + the candidate need 3 — every pair shows the PASS only")
    print(f"configs : {', '.join(configs)}, {args.repeats} repeat(s) each")
    print(f"verify  : shown {args.verify_images}s when it carries examples")
    aids = _aids(args)
    print(f"aids    : refine mode {aids['refine_mode']}"
          f"{' (at most ' + str(LLM_BBOX_MARKS_MAX) + ' marks)' if aids['refine_mode'] == 'marks' else ''}, "
          f"reference text {'on' if aids['reference_text'] else 'off'}, "
          f"verify partial {'on' if aids['verify_partial'] else 'off'}, "
          f"verify min span {aids['verify_min_span']:g}")
    print(f"images  : {len(paths)} under {directory}\n")

    log = _CallLog()
    ledger.record_call = log.record
    records: list[dict] = []
    started = time.monotonic()

    for path in paths:
        if reference_path is not None and path.resolve() == reference_path:
            print(f"{path.name}: the reference image — never its own candidate, skipped")
            continue
        if path.name in stored_pages:
            print(f"{path.name}: a --references page was saved from it — never its own "
                  "candidate, skipped")
            continue
        labels = criteria_map.get(path.name) or []
        if not labels:
            print(f"{path.name}: no criteria configured — skipped")
            continue
        original, working, geometry = _load(path)
        if original is None:
            print(f"{path.name}: unreadable — skipped", file=sys.stderr)
            continue

        image_b64 = codec.encode_image_to_base64(working)
        detector = await _detector_boxes(working, labels, geometry)
        boxes: Truth = truth.get(path.name) or {"criteria": {}, "decoys": {}, "absent": []}
        print(f"{path.name} ({geometry.width}x{geometry.height})")
        # The marks refine's lines: one OCR pass per image, as the service's
        # text layer is one pass per page.
        text_lines = _ocr_lines(path, original) if aids["refine_mode"] == "marks" else None

        for label in labels:
            if image_examples:
                ask_examples, crop_examples = image_examples.get(label, ([], []))
            elif stored:
                ask_examples, crop_examples = await _stored_guide(
                    label, stored, spec, with_text=args.reference_text,
                )
            else:
                ask_examples, crop_examples = [], []
            for repeat in range(1, args.repeats + 1):
                # One example per (candidate, criterion, repeat), the same in
                # every configuration so the configurations compare fairly.
                reference_image = reference_path.name if reference_path else None
                reference_note = None
                if args.references_from_truth:
                    reference_image = _truth_reference(
                        path.name, label, repeat, truth, groups, set(by_name)
                    )
                    built = (truth_example(reference_image, label)
                             if reference_image is not None else None)
                    if reference_image is None:
                        reference_note = NO_TRUTH_REFERENCE
                    elif built is None:
                        reference_note = f"{reference_image} would not load — run unguided"
                    ask_examples, crop_examples = built or ([], [])
                    print(f"    {label[:30]} #{repeat}: example {reference_image or 'none'} "
                          f"{'(' + reference_note + ')' if reference_note else ''}".rstrip())
                # --fail-from-decoys: a FAIL example AFTER the PASS one, in
                # every step that shows examples (new lists — the PASS pair
                # is cached and shared across repeats).
                fail_reference_image = None
                fail_reference_note = None
                decoy = fail_map.get(label)
                if decoy is not None:
                    if not ask_examples:
                        fail_reference_note = FAIL_NEEDS_PASS
                    elif not fail_room:
                        fail_reference_note = FAIL_NEEDS_ROOM.format(
                            model=spec.id, images=spec.max_images_per_prompt)
                    else:
                        fail_reference_image = _truth_fail_reference(
                            path.name, decoy, repeat, truth, groups, set(by_name)
                        )
                        built_fail = (fail_example(fail_reference_image, label, decoy)
                                      if fail_reference_image is not None else None)
                        if fail_reference_image is None:
                            fail_reference_note = NO_FAIL_REFERENCE.format(decoy=decoy)
                        elif built_fail is None:
                            fail_reference_note = (
                                f"{fail_reference_image} would not load — PASS only")
                        else:
                            ask_examples = list(ask_examples) + built_fail[0]
                            crop_examples = list(crop_examples) + built_fail[1]
                    print(f"    {label[:30]} #{repeat}: FAIL example "
                          f"{fail_reference_image or 'none'} "
                          f"{'(' + fail_reference_note + ')' if fail_reference_note else ''}"
                          .rstrip())
                for config in configs:
                    guide_ask, guide_refine, guide_verify = CONFIGS[config]
                    first_row = len(log.rows)
                    first_answer = len(log.answers)
                    t0 = time.monotonic()
                    regions, loc = await llm_boxes.locate_criterion(
                        label,
                        image_b64=image_b64,
                        original_image=original,
                        geometry=geometry,
                        detector_regions=detector.get(label),
                        max_attempts=args.attempts,
                        working_image=working,
                        model=spec,
                        ask_examples=ask_examples,
                        crop_examples=crop_examples,
                        # composite: the ask's composites; crop: None, so
                        # the loop uses crop_examples as the service does.
                        verify_examples=(
                            ask_examples if args.verify_images == "composite" else None
                        ),
                        guide_ask=guide_ask,
                        guide_refine=guide_refine,
                        guide_verify=guide_verify,
                        text_lines=text_lines,
                        refine_mode=aids["refine_mode"],
                        verify_partial=aids["verify_partial"],
                        verify_min_span=aids["verify_min_span"],
                        box_mode=box_mode,
                    )
                    elapsed = time.monotonic() - t0
                    first = loc.attempts[0] if loc.attempts else None
                    accepted = next((a for a in loc.attempts if a.accepted), None)
                    record = {
                        "image": path.name,
                        "criterion": label,
                        "config": config,
                        "repeat": repeat,
                        "box_mode": box_mode,
                        "attempt_1_valid": bool(first and first.valid),
                        "attempt_1_reject": first.reject if first else "no attempt made",
                        "any_valid": any(a.valid for a in loc.attempts),
                        "verify_scores": [a.verify_score for a in loc.attempts if a.valid],
                        "accepted": accepted is not None,
                        "accepted_attempt": loc.accepted_attempt,
                        # The loop's own sentence for "the model answered bbox: null".
                        "bbox_null": any(
                            (a.reject or "").startswith("you answered bbox: null")
                            for a in loc.attempts
                        ),
                        "attempts": len(loc.attempts),
                        "calls": loc.calls,
                        "guided": dict(loc.guided),
                        "verify_images": args.verify_images,
                        **aids,
                        "reference_image": reference_image,
                        "reference_note": reference_note,
                        # --fail-from-decoys: the FAIL example's page (null:
                        # none shown, or an unmapped criterion) and why not.
                        "fail_reference_image": fail_reference_image,
                        "fail_reference_note": fail_reference_note,
                        # What the example captions quoted (any guided step's
                        # examples are the same; null when none was shown).
                        "example_text": (
                            next((e.text for e in crop_examples + ask_examples if e.text), None)
                            if aids["reference_text"] and any(CONFIGS[config]) else None
                        ),
                        "detector_iou": accepted.detector_iou if accepted else None,
                        "detector_boxes": len(detector.get(label) or []),
                        "seconds": round(elapsed, 2),
                        "bbox_px": accepted.bbox_px if accepted else None,
                        "truth_px": boxes["criteria"].get(label),
                        **_against_truth(accepted.bbox_px if accepted else None, label,
                                         boxes, geometry),
                        "attempt_log": [_attempt_entry(a) for a in loc.attempts],
                        "answers": log.answers[first_answer:],
                        "call_log": log.rows[first_row:],
                    }
                    records.append(record)
                    mark = "OK " if record["accepted"] else "-- "
                    detail = (
                        f"attempt {loc.accepted_attempt}, verify {accepted.verify_score}"
                        if accepted
                        else (first.reject if first else "no answer")
                    )
                    if record["expected"] == "absent":
                        hit = "  absent: right" if record["correct"] else "  absent: WRONG"
                    else:
                        hit = "" if record["hit"] is None else (
                            "  HIT" if record["hit"] else "  miss")
                    iou = (
                        f", iou {record['detector_iou']:.2f}"
                        if record["detector_iou"] is not None
                        else ""
                    )
                    print(f"  {mark} {config:<7}#{repeat} {label[:30]:<31} {detail}{iou}{hit}"
                          f"  ({elapsed:.1f}s)")
        print()

    summary = _summarise(records, time.monotonic() - started, spec.id, configs, bool(truth),
                         args.verify_images, aids, fail_map, spec.max_images_per_prompt,
                         box_mode=box_mode)
    _print_summary(summary)
    if args.write_failures:
        failing, measured = _failures(records)
        pathlib.Path(args.write_failures).write_text(
            json.dumps(failing, indent=2), encoding="utf-8"
        )
        print(f"\n{sum(len(v) for v in failing.values())} of {measured} pair(s) hit in under "
              f"{FAILURE_HIT_RATE:.0%} of their 'off' runs — wrote {args.write_failures} "
              "(use it as --subset)")
    if args.out:
        out = pathlib.Path(args.out)
        out.write_text(
            json.dumps({"summary": summary, "records": records}, indent=2),
            encoding="utf-8",
        )
        print(f"\nwrote {out}")
    return summary


def _aids(args) -> dict:
    """The loop's opt-in aids this run sets — passed to the loop explicitly,
    printed in the header, kept in ``summary.config`` and on every record."""
    return {
        "refine_mode": "marks" if args.refine_mode == "marks" else "grid",
        "reference_text": bool(args.reference_text),
        "verify_partial": bool(args.verify_partial),
        "verify_min_span": float(args.verify_min_span),
    }


def _rate(values: list[bool]) -> float:
    return (sum(1 for v in values if v) / len(values)) if values else 0.0


def _landed_rates(rows: list[dict]) -> dict[str, float]:
    """``{name: share of rows}`` for the criteria / decoys accepted boxes
    landed on (``landed_on``), sorted by name."""
    landed: dict[str, int] = {}
    for r in rows:
        if r["landed_on"]:
            landed[r["landed_on"]] = landed.get(r["landed_on"], 0) + 1
    return {other: round(count / len(rows), 3) for other, count in sorted(landed.items())}


def _mean(values: list, digits: int = 3):
    values = [v for v in values if v is not None]
    return round(statistics.fmean(values), digits) if values else None


def _summarise(
    records: list[dict], elapsed: float, model_id: str, configs: list[str], scored: bool,
    verify_images: str, aids: dict | None = None, fail_map: dict | None = None,
    max_images: int | None = None, *, box_mode: str = DEFAULT_BOX_MODE,
) -> dict:
    """Per configuration: the rates overall and per criterion, and what each
    call kind cost. ``fail_map`` (``--fail-from-decoys``, ``{criterion:
    decoy}``), the model's ``max_images`` and the ``box_mode`` go into
    ``config``."""

    def block(rows: list[dict]) -> dict:
        valid_first = [r["attempt_1_valid"] for r in rows]
        verified = [s for r in rows for s in r["verify_scores"] if s is not None]
        accepted = [r for r in rows if r["accepted"]]
        ious = [r["detector_iou"] for r in accepted if r["detector_iou"] is not None]
        out = {
            "n": len(rows),
            "attempt_1_valid_rate": round(_rate(valid_first), 3),
            "verify_pass_rate": round(
                _rate([s >= LLM_BBOX_VERIFY_PASS for s in verified]), 3
            ),
            "accepted_rate": round(_rate([r["accepted"] for r in rows]), 3),
            "bbox_null_rate": round(_rate([r["bbox_null"] for r in rows]), 3),
            "mean_attempts_to_accept": (
                round(statistics.fmean(r["accepted_attempt"] for r in accepted), 2)
                if accepted else None
            ),
            "mean_calls": round(statistics.fmean(r["calls"] for r in rows), 2) if rows else None,
            "mean_detector_iou": round(statistics.fmean(ious), 3) if ious else None,
            "iou_at_least_0_5_rate": round(_rate([i >= 0.5 for i in ious]), 3) if ious else None,
        }
        # Marks mode: of the attempts that went through a refine, how many
        # the marks pass refined (the rest fell back to the grid).
        refines = [a.get("refine_mode") for r in rows for a in r["attempt_log"]
                   if a.get("refine_mode")]
        if refines:
            out["marks_refined_rate"] = round(_rate([m == "marks" for m in refines]), 3)
        # --fail-from-decoys: of the runs of a MAPPED criterion in a config
        # that shows examples, how many carried the FAIL beside the PASS (the
        # rest have a fail_reference_note saying why not).
        mapped = [r for r in rows if any(CONFIGS[r["config"]])
                  and (r.get("fail_reference_image") or r.get("fail_reference_note"))]
        if mapped:
            out["fail_example_rate"] = round(_rate([
                bool(r.get("fail_reference_image")) and not r.get("fail_reference_note")
                for r in mapped
            ]), 3)
        # Present pairs only (an absent run's `hit` is None): the hit rate
        # never sees a page without the feature.
        truthed = [r for r in rows if r["hit"] is not None]
        if scored and truthed:
            out.update({
                "hit_rate": round(_rate([r["hit"] for r in truthed]), 3),
                "false_accept_rate": round(
                    _rate([r["accepted"] and not r["hit"] for r in truthed]), 3
                ),
                "mean_truth_iou": _mean([r["iou"] for r in truthed]),
                "mean_center_error_grid": _mean([r["center_error_grid"] for r in truthed], 1),
                "landed_on_rates": _landed_rates(truthed),
            })
        # Absent pairs on their own: right is no box at all.
        absent = [r for r in rows if r.get("expected") == "absent"]
        if scored and absent:
            out["absent"] = {
                "n": len(absent),
                "correct_rate": round(_rate([r["correct"] for r in absent]), 3),
                "wrong_accept_rate": round(_rate([not r["correct"] for r in absent]), 3),
                "bbox_null_rate": round(_rate([r["bbox_null"] for r in absent]), 3),
                "landed_on_rates": _landed_rates(absent),
            }
        return out

    def calls(rows: list[dict]) -> dict:
        logged = [c for r in rows for c in r["call_log"]]
        per_kind = {}
        for kind in LOOP_KINDS:
            mine = [c for c in logged if c["kind"] == kind]
            per_kind[kind] = {
                "calls": len(mine),
                "failed": sum(1 for c in mine if not c["ok"]),
                "finish_length": sum(1 for c in mine if c.get("finish") == "length"),
                "mean_prompt_tokens": _mean([c["prompt_tokens"] for c in mine], 1),
                "mean_seconds": _mean([c["seconds"] for c in mine], 2),
            }
        return per_kind

    names = sorted({r["criterion"] for r in records})
    by_config = {}
    for config in configs:
        rows = [r for r in records if r["config"] == config]
        by_config[config] = {
            "overall": block(rows),
            "per_criterion": {
                name: block([r for r in rows if r["criterion"] == name]) for name in names
            },
            "calls_per_kind": calls(rows),
        }
    return {
        "configs": by_config,
        "elapsed_seconds": round(elapsed, 1),
        "config": {
            "model": model_id,
            "box_mode": box_mode,
            "verify_pass": LLM_BBOX_VERIFY_PASS,
            "min_area": LLM_BBOX_MIN_AREA,
            "max_area": LLM_BBOX_MAX_AREA,
            "refine": LLM_BBOX_REFINE,
            "verify_images": verify_images,
            **(aids or {}),
            "marks_max": LLM_BBOX_MARKS_MAX,
            "fail_from_decoys": dict(fail_map or {}),
            "max_images_per_prompt": max_images,
            "detector": detector_client.status(),
        },
    }


def _pct(value) -> str:
    """A rate for the table, or n/a. No nested f-strings — the container runs
    Python 3.11, where an f-string cannot reuse its own quote character."""
    return "n/a" if value is None else format(value, ".0%")


def _row(name: str, row: dict) -> str:
    iou = row["mean_detector_iou"]
    iou_text = "n/a" if iou is None else format(iou, ".2f")
    attempts = row["mean_attempts_to_accept"] or 0
    return (
        f"{name[:27]:<28}{row['n']:>4}{row['attempt_1_valid_rate']:>10.0%}"
        f"{row['verify_pass_rate']:>9.0%}{row['accepted_rate']:>10.0%}"
        f"{_pct(row.get('hit_rate')):>7}{_pct(row.get('false_accept_rate')):>8}"
        f"{row['bbox_null_rate']:>7.0%}{attempts:>10.2f}{iou_text:>8}"
    )


def _print_absent(row: dict) -> None:
    """A block's absent pairs, under its row — never in its hit columns
    (which count present pairs only)."""
    absent = row.get("absent")
    if not absent:
        return
    print(f"    absent: {absent['n']} run(s) — right (no box) {absent['correct_rate']:.0%}, "
          f"wrong accept {absent['wrong_accept_rate']:.0%}, "
          f"said bbox null {absent['bbox_null_rate']:.0%}")
    for other, rate in absent["landed_on_rates"].items():
        print(f"      wrong box landed on {other!r}: {rate:.0%} of absent runs")


def _print_summary(summary: dict) -> None:
    header = (
        f"{'criterion':<28}{'n':>4}{'a1 valid':>10}{'verify':>9}"
        f"{'accepted':>10}{'hit':>7}{'false+':>8}{'null':>7}{'attempts':>10}{'iou':>8}"
    )
    for config, block in summary["configs"].items():
        print("=" * len(header))
        print(f"configuration: {config} (examples shown to: "
              f"{', '.join(k for k, on in zip(LOOP_STEPS, CONFIGS[config]) if on) or 'nothing'})")
        print(header)
        print("-" * len(header))
        for name, row in block["per_criterion"].items():
            print(_row(name, row))
            for other, rate in (row.get("landed_on_rates") or {}).items():
                print(f"    landed on {other!r}: {rate:.0%} of runs")
            _print_absent(row)
        print("-" * len(header))
        print(_row("OVERALL", block["overall"]))
        _print_absent(block["overall"])
        marks_rate = block["overall"].get("marks_refined_rate")
        if marks_rate is not None:
            print(f"  marks refined {marks_rate:.0%} of the refines (the rest fell back to "
                  "the grid — attempt_log[].marks_fallback says why)")
        fail_rate = block["overall"].get("fail_example_rate")
        if fail_rate is not None:
            print(f"  FAIL example beside the PASS in {fail_rate:.0%} of the mapped runs "
                  "(the rest: fail_reference_note says why)")
        for kind, cost in block["calls_per_kind"].items():
            if not cost["calls"]:
                continue                # the other box mode's kinds
            tokens = cost["mean_prompt_tokens"]
            seconds = cost["mean_seconds"]
            print(f"  {kind:<11} {cost['calls']:>4} calls ({cost['failed']} failed, "
                  f"finish length {_finish_length(kind, cost['finish_length'])}), "
                  f"prompt tokens {'n/a' if tokens is None else tokens}, "
                  f"{'n/a' if seconds is None else seconds}s each")
    print("=" * len(header))
    print(f"{summary['elapsed_seconds']}s total.")
    off = summary["configs"].get("off", {}).get("overall")
    if off and off["attempt_1_valid_rate"] < 0.5:
        print(
            "\nAttempt-1 validity is under 50%: most first answers are not usable "
            "boxes. Per the regions plan § 3.3, prefer the open-vocabulary "
            "detector (a `detector` criterion) as the primary source and keep "
            "llm criteria with options.boxes as the fallback for labels it "
            "cannot name."
        )
    if off and off["mean_detector_iou"] is not None and off["mean_detector_iou"] < 0.5:
        print(
            "\nMean IoU with the detector is under 0.5: the two sources disagree "
            "about what these criteria mean. Re-word the criteria before "
            "re-tuning any threshold."
        )


# ---------------------------------------------------------------------------
# --gate: is boxes.mode "fast" shown no worse than reasoned? (ZT-603 phase 4)
# ---------------------------------------------------------------------------

# The verdicts, and the exit code each gives.
GATE_EXIT = {"PASS": 0, "FAIL": 1, "INCONCLUSIVE": 2}
NOT_MEASURED = "NOT MEASURED"
# The checks per cell: (name, the pairs it reads — "present" / "absent" truth,
# None every pair —, whether a higher rate is better, end to end only).
GATE_CHECKS: tuple[tuple[str, str | None, bool, bool], ...] = (
    ("hit", "present", True, False),
    ("wrong box", "present", False, False),
    ('right "not found"', "absent", True, False),
    ("error", None, False, True),
)
_TOOLS = {"loop": "loop-only (grounding_experiment.py)",
          "e2e": "end to end (reference_box_assess.py)"}
# Δ and its bounds are rounded to this many decimals before a verdict reads them: a rate
# is a ratio of run counts, and a float difference of two lands a hair off the exact
# value (0.95 − 1.0 is −0.050000000000000044), which would turn a loss of exactly δ —
# PASS by the rule — into FAIL. Two different Δs (ratios of run counts) differ by far
# more than 1e-12, so the rounding moves nothing else.
_DELTA_DECIMALS = 12


def _template(fmt: str) -> re.Pattern:
    """A config sentence's format string as a pattern that matches every
    sentence formatted from it (each ``{field}`` any text)."""
    parts = []
    for literal, field_name, _, _ in string.Formatter().parse(fmt):
        parts.append(re.escape(literal))
        if field_name is not None:
            parts.append(".*?")
    return re.compile("".join(parts), re.S)


# Every sentence a marks attempt's ``marks_fallback`` can hold, by the
# constant (config.py) or the raise site (llm/boxes.py: parse_marks,
# _refine_by_marks' cap, marks_lines_in's no-lines) it was formatted from —
# so ``--gate`` counts fallbacks by template and never prints a filled one.
MARKS_FALLBACK_TEMPLATES: tuple[tuple[str, re.Pattern], ...] = (
    ("FAST_MARKS_CEILING", _template(FAST_MARKS_CEILING)),
    ("FAST_MARKS_EMPTY", _template(FAST_MARKS_EMPTY)),
    ("FAST_MARKS_NONE", _template(FAST_MARKS_NONE)),
    ("FAST_MARKS_NOT_NUMBERS", _template(FAST_MARKS_NOT_NUMBERS)),
    ("MARKS_NO_ANSWER", _template(MARKS_NO_ANSWER)),
    ("a mark out of range", re.compile(r"mark -?\d+ is not one of the \d+ marks shown")),
    ("over the marks cap",
     re.compile(r"\d+ .+? text lines lie inside the refine window, over the cap of \d+")),
    ("no text line in the window",
     re.compile(r"no text line lies inside the refine window \(.*\)", re.S)),
    ("marks: null", re.compile(re.escape(
        "the model answered marks: null — none of the marked lines is the feature"))),
    ("no 'marks' key", re.compile(re.escape("the marks answer had no 'marks' key"))),
    ("not a list of mark numbers",
     re.compile(r"'marks' was not a list of mark numbers \(.*\)", re.S)),
)
# The sentence an attempt is told when a step's model answer was unusable,
# and the step it belongs to.
_NO_ANSWER = (("ask", "reject", BOX_ASK_NO_ANSWER),
              ("refine", "refine_reject", BOX_REFINE_NO_ANSWER),
              ("marks", "marks_fallback", MARKS_NO_ANSWER))
# An attempt key any of which says the partial check ran (verify_partial on): its answer,
# or a fast partial readout's data / error when it could not be read.
_PARTIAL_RAN = ("verify_partial", "verify_partial_readout", "verify_partial_error")


def _fallback_template(sentence: str) -> str:
    """The name of the template ``sentence`` was formatted from, or "other"."""
    return next((name for name, pattern in MARKS_FALLBACK_TEMPLATES
                 if pattern.fullmatch(sentence)), "other")


class GateSide:
    """One side of ``--gate``: its files (one per SET, in order), each set's
    records (``size_mismatch`` runs left out and counted), the tool that
    wrote them and each file's own name for its run (an end-to-end
    ``--label`` / a loop-only file's model). A plain class, not a dataclass:
    the tests load this script by its path."""

    def __init__(self, mode: str, paths: list[pathlib.Path]) -> None:
        self.mode = mode
        self.tool = ""
        self.paths = paths
        self.sets: list[list[dict]] = []
        self.names: list[str] = []
        self.size_mismatch = 0


def _gate_file(path: pathlib.Path) -> tuple[str, dict]:
    """``(tool, data)`` for an ``--out`` file of either tool, or exit."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"--gate: {path}: cannot be read as JSON ({type(exc).__name__})")
    if isinstance(data, dict) and isinstance(data.get("records"), list):
        if isinstance(data.get("config"), dict) and "references" in data:
            return "e2e", data
        if isinstance(data.get("summary"), dict) and "configs" in data["summary"]:
            return "loop", data
    raise SystemExit(f"--gate: {path} is not an --out file of grounding_experiment.py or "
                     "reference_box_assess.py")


def _run_name(tool: str, data: dict) -> str:
    if tool == "e2e":
        config = data["config"]
        return f"label {config.get('label')!r}, model {config.get('model') or 'the default'}"
    return f"model {((data.get('summary') or {}).get('config') or {}).get('model')}"


def _refine_of(tool: str, record: dict):
    """The refine mode a run ran under: a loop-only record's ``refine_mode``,
    an end-to-end record's ``refine`` (what the run sent)."""
    return record.get("refine_mode") if tool == "loop" else record.get("refine")


def _errored(tool: str, record: dict) -> bool:
    """An end-to-end run that did not finish ``ok`` (a unit error, a failed,
    cancelled or timed-out job, a missing entry). A loop-only run never
    errors: a failed call is a rejected attempt."""
    return tool == "e2e" and record.get("status") != "ok"


def gate_side(mode: str, arg: str) -> GateSide:
    """The ``--gate`` side ``arg`` (a comma list of ``--out`` files, one per
    set) holding ``mode`` (reasoned | fast), with every refusal checked:
    a record without ``box_mode`` or its refine mode, a record of the other
    mode, one criterion under two refine or box modes in a file, a loop-only
    record whose ``config`` is not ``off``, files from both tools."""
    paths = [pathlib.Path(p.strip()) for p in arg.split(",") if p.strip()]
    if not paths:
        raise SystemExit(f"--gate: the {mode.upper()} side names no file")
    side = GateSide(mode, paths)
    for path in paths:
        tool, data = _gate_file(path)
        if side.tool and tool != side.tool:
            raise SystemExit(f"--gate: {path} is {_TOOLS[tool]}, the other files are "
                             f"{_TOOLS[side.tool]} — compare files of one tool")
        side.tool = tool
        side.names.append(_run_name(tool, data))
        refines: dict[str, set] = {}
        modes: dict[str, set] = {}
        kept: list[dict] = []
        for record in data["records"]:
            if not isinstance(record, dict):
                raise SystemExit(f"--gate: {path}: a record is not an object")
            if "box_mode" not in record:
                raise SystemExit(
                    f"--gate: {path}: a record has no box_mode — a file from before ZT-603 "
                    "phase 4; re-run it on this build (it can only be --context)")
            if record["box_mode"] != mode:
                raise SystemExit(
                    f"--gate: {path} is on the {mode.upper()} side but holds a "
                    f"{record['box_mode']!r} record — the sides are REASONED FAST, in that "
                    "order")
            if tool == "loop" and record.get("config") != "off":
                raise SystemExit(
                    f"--gate: {path}: a loop-only record ran configuration "
                    f"{record.get('config')!r}; the gate compares the unguided loop (--configs off)")
            if _refine_of(tool, record) is None:
                raise SystemExit(f"--gate: {path}: a record has no refine mode")
            criterion = record.get("criterion")
            refines.setdefault(criterion, set()).add(_refine_of(tool, record))
            modes.setdefault(criterion, set()).add(record["box_mode"])
            if record.get("status") == "size_mismatch":
                side.size_mismatch += 1
            else:
                kept.append(record)
        for criterion, seen in [*refines.items(), *modes.items()]:
            if len(seen) > 1:
                raise SystemExit(
                    f"--gate: {path}: criterion {criterion!r} ran under {sorted(seen)} — one "
                    "refine mode and one box mode per criterion and file")
        side.sets.append(kept)
    return side


def _cells(tool: str, sets: list[list[dict]]) -> dict[tuple, dict[tuple, list[dict]]]:
    """``{cell: {(set, page): [runs]}}`` — a cell is (criterion, refine mode)."""
    out: dict[tuple, dict[tuple, list[dict]]] = {}
    for index, records in enumerate(sets):
        for record in records:
            cell = (record.get("criterion"), _refine_of(tool, record))
            out.setdefault(cell, {}).setdefault((index, record.get("image")), []).append(record)
    return out


def _expected(runs: list[dict]) -> str | None:
    """A pair's truth: present / absent, from any of its runs (a failed job's
    run has none of its own)."""
    return next((r["expected"] for r in runs if r.get("expected")), None)


def _tally(check: str, tool: str, runs: list[dict]) -> tuple[int, int]:
    """``(successes, eligible runs)`` of one side of one pair for ``check``:
    the accuracy checks read the runs that did not error, the error check
    every run."""
    if check == "error":
        return sum(1 for r in runs if _errored(tool, r)), len(runs)
    ok = [r for r in runs if not _errored(tool, r)]
    if check == "hit":
        return sum(1 for r in ok if r.get("hit")), len(ok)
    if check == "wrong box":
        return sum(1 for r in ok if r.get("accepted") and not r.get("hit")), len(ok)
    return sum(1 for r in ok if r.get("correct")), len(ok)


def _quantile(values: list[float], q: float) -> float:
    """The ``q`` quantile of sorted ``values``, linearly interpolated."""
    position = q * (len(values) - 1)
    low = math.floor(position)
    high = min(low + 1, len(values) - 1)
    return values[low] + (values[high] - values[low]) * (position - low)


def _bootstrap(pairs: list[tuple], draws: int, seed: int) -> tuple[float, float]:
    """The one-sided bounds of Δ (the ``1 − GROUNDING_GATE_BOUND`` and
    ``GROUNDING_GATE_BOUND`` quantiles): each draw resamples every set's
    pairs with replacement (a pair keeps both sides' runs) and recomputes
    Δ = fast's pooled rate − reasoned's (rounded to ``_DELTA_DECIMALS``, as
    the bounds are). A fresh generator from ``seed`` per check, so a re-run
    prints the same bounds."""
    rng = random.Random(seed)
    strata: dict[int, list[tuple]] = {}
    for pair in pairs:
        strata.setdefault(pair[0], []).append(pair[1:])
    groups = [strata[key] for key in sorted(strata)]
    deltas: list[float] = []
    for _ in range(draws):
        succ_r = runs_r = succ_f = runs_f = 0
        for members in groups:
            for s_r, n_r, s_f, n_f in rng.choices(members, k=len(members)):
                succ_r += s_r
                runs_r += n_r
                succ_f += s_f
                runs_f += n_f
        deltas.append(round(succ_f / runs_f - succ_r / runs_r, _DELTA_DECIMALS))
    deltas.sort()
    return (round(_quantile(deltas, 1 - GROUNDING_GATE_BOUND), _DELTA_DECIMALS),
            round(_quantile(deltas, GROUNDING_GATE_BOUND), _DELTA_DECIMALS))


def _verdict(lower: float, upper: float, higher_better: bool, delta_max: float) -> str:
    """PASS: the bound on the worse side is within δ; FAIL: the bound on the
    better side is past δ (shown worse by more than δ); else INCONCLUSIVE."""
    if higher_better:
        if lower >= -delta_max:
            return "PASS"
        return "FAIL" if upper < -delta_max else "INCONCLUSIVE"
    if upper <= delta_max:
        return "PASS"
    return "FAIL" if lower > delta_max else "INCONCLUSIVE"


def _rate_of(pairs: list[tuple], side: int) -> float | None:
    """A side's pooled run rate over ``pairs`` (``side`` 0 reasoned, 1 fast)."""
    runs = sum(p[2 + 2 * side] for p in pairs)
    return sum(p[1 + 2 * side] for p in pairs) / runs if runs else None


def _gate_check(name: str, higher_better: bool, pairs: list[tuple], *, max_rate_loss: float,
                draws: int, seed: int) -> dict:
    """One check of one cell over its pairs ``(set, s_reasoned, n_reasoned,
    s_fast, n_fast)``: both sides' pooled rates, Δ, the bounds, the pairs
    and runs, each set's rates and the verdict."""
    rate_r, rate_f = _rate_of(pairs, 0), _rate_of(pairs, 1)
    out: dict[str, Any] = {
        "check": name, "higher_is_better": higher_better, "pairs": len(pairs),
        "runs": [sum(p[2] for p in pairs), sum(p[4] for p in pairs)],
        "reasoned": rate_r, "fast": rate_f,
        "delta": None if rate_r is None else round(rate_f - rate_r, _DELTA_DECIMALS),
        "lower": None, "upper": None,
        "per_set": {
            index: {"pairs": len(mine), "reasoned": _rate_of(mine, 0), "fast": _rate_of(mine, 1)}
            for index in sorted({p[0] for p in pairs})
            for mine in [[p for p in pairs if p[0] == index]]
        },
    }
    if len(pairs) < GROUNDING_GATE_MIN_PAIRS:
        out["verdict"] = NOT_MEASURED
        return out
    out["lower"], out["upper"] = _bootstrap(pairs, draws, seed)
    out["verdict"] = _verdict(out["lower"], out["upper"], higher_better, max_rate_loss)
    return out


def _overall(verdicts: list[str]) -> str:
    """FAIL if any check fails; PASS if every measured check passes (and one
    was measured); INCONCLUSIVE otherwise."""
    if "FAIL" in verdicts:
        return "FAIL"
    measured = [v for v in verdicts if v != NOT_MEASURED]
    return "PASS" if measured and all(v == "PASS" for v in measured) else "INCONCLUSIVE"


def _good(runs_rate: float | None) -> bool:
    """A pair is good on a side when its rate is at least FAILURE_HIT_RATE —
    the ``--write-failures`` rule (under it, the pair is a failure)."""
    return runs_rate is not None and runs_rate >= FAILURE_HIT_RATE


def box_mode_gate(
    reasoned_sets: list[list[dict]],
    fast_sets: list[list[dict]],
    *,
    tool: str,
    max_rate_loss: float = GROUNDING_GATE_MAX_RATE_LOSS,
    draws: int = GROUNDING_GATE_BOOTSTRAP_DRAWS,
    seed: int = GROUNDING_GATE_BOOTSTRAP_SEED,
) -> dict:
    """The gate's numbers: per cell (criterion, refine mode) every check of
    ``GATE_CHECKS`` (``_gate_check``) over the pairs (set, page) with runs
    on both sides, the pairs on one side only (dropped, counted), the pairs
    worse / better and mean calls; then the overall verdict. Stdlib only;
    the sides are lists of sets, each a list of records of ``tool``."""
    by_side = (_cells(tool, reasoned_sets), _cells(tool, fast_sets))
    cells_out = []
    verdicts: list[str] = []
    for cell in sorted(set(by_side[0]) | set(by_side[1]), key=lambda c: (str(c[0]), str(c[1]))):
        mine_r, mine_f = by_side[0].get(cell, {}), by_side[1].get(cell, {})
        keys = sorted(set(mine_r) & set(mine_f), key=lambda k: (k[0], str(k[1])))
        checks = []
        moved: dict[str, list[int]] = {}
        for name, truth, higher, e2e_only in GATE_CHECKS:
            if e2e_only and tool != "e2e":
                continue
            pairs = []
            for key in keys:
                if truth is not None and _expected(mine_r[key] + mine_f[key]) != truth:
                    continue
                s_r, n_r = _tally(name, tool, mine_r[key])
                s_f, n_f = _tally(name, tool, mine_f[key])
                if n_r and n_f:
                    pairs.append((key[0], s_r, n_r, s_f, n_f))
            check = _gate_check(name, higher, pairs, max_rate_loss=max_rate_loss,
                                draws=draws, seed=seed)
            checks.append(check)
            verdicts.append(check["verdict"])
            if name in ("hit", 'right "not found"'):
                worse = sum(1 for p in pairs if _good(p[1] / p[2]) and not _good(p[3] / p[4]))
                better = sum(1 for p in pairs if not _good(p[1] / p[2]) and _good(p[3] / p[4]))
                moved[name] = [worse, better]
        runs_r = [r for key in keys for r in mine_r[key]]
        runs_f = [r for key in keys for r in mine_f[key]]
        cells_out.append({
            "criterion": cell[0], "refine": cell[1], "checks": checks,
            "dropped": [len(set(mine_r) - set(mine_f)), len(set(mine_f) - set(mine_r))],
            "pairs_worse_better": moved,
            "mean_calls": [_mean([r.get("calls") for r in runs_r], 2),
                           _mean([r.get("calls") for r in runs_f], 2)],
        })
    return {"tool": tool, "max_rate_loss": max_rate_loss, "draws": draws, "seed": seed,
            "cells": cells_out, "verdict": _overall(verdicts)}


def _matched_runs(tool: str, side: list[list[dict]], other: list[list[dict]]) -> list[dict]:
    """``side``'s runs of the pairs that also have runs on ``other``."""
    mine, theirs = _cells(tool, side), _cells(tool, other)
    return [r for cell, pairs in mine.items() for key, runs in pairs.items()
            if key in theirs.get(cell, {}) for r in runs]


def gate_diagnostics(tool: str, runs: list[dict]) -> dict:
    """One side's never-gating numbers over its matched runs — counts and
    rates only, never a sentence or model text: model seconds, finish length
    and failed calls per kind; attempt-1 validity; the verify pass rate
    (accepted of the valid attempts); bbox null; where wrong boxes landed;
    the attempts told a step's answer was unusable; loop-only, the unusable
    answers per kind (``answers[].ok`` false); the marks fallbacks by
    template; the error kinds; and the partial-yes numbers."""
    kinds: dict[str, dict] = {}

    def kind_block(kind: str) -> dict:
        return kinds.setdefault(kind, {"calls": 0, "seconds": 0.0, "finish_length": 0,
                                       "failed": 0, "unusable": 0})

    for record in runs:
        if tool == "loop":
            for row in record.get("call_log") or []:
                block = kind_block(row.get("kind") or "other")
                block["calls"] += 1
                block["seconds"] += float(row.get("seconds") or 0.0)
                block["finish_length"] += row.get("finish") == "length"
                block["failed"] += not row.get("ok", True)
            for answer in record.get("answers") or []:
                kind_block(answer.get("kind") or "other")["unusable"] += not answer.get("ok", True)
        else:
            for kind, counts in (record.get("model_calls") or {}).items():
                block = kind_block(kind)
                for key in ("calls", "finish_length", "failed"):
                    block[key] += int(counts.get(key) or 0)
                block["seconds"] += float(counts.get("seconds") or 0.0)
    for block in kinds.values():
        block["seconds"] = round(block["seconds"], 1)
    attempts = [a for r in runs for a in r.get("attempt_log") or [] if isinstance(a, dict)]
    firsts = [(r.get("attempt_log") or [None])[0] for r in runs if r.get("attempt_log")]
    valid = [a for a in attempts if a.get("valid")]
    no_answer = {step: sum(1 for a in attempts if a.get(key) == sentence)
                 for step, key, sentence in _NO_ANSWER}
    fallbacks = Counter(_fallback_template(str(a["marks_fallback"]))
                        for a in attempts if a.get("marks_fallback"))
    landed = Counter(r["landed_on"] for r in runs if r.get("landed_on"))
    errors = Counter((r.get("error_kind") or r.get("status")) for r in runs
                     if _errored(tool, r))
    return {
        "runs": len(runs),
        "kinds": {k: kinds[k] for k in sorted(kinds)},
        "attempt_1_valid_rate": _rate([bool(a and a.get("valid")) for a in firsts]) if firsts else None,
        "verify_pass_rate": _rate([bool(a.get("accepted")) for a in valid]) if valid else None,
        "bbox_null_rate": _rate([bool(r.get("bbox_null")) for r in runs]) if runs else None,
        "landed_on": dict(sorted(landed.items())),
        "attempts": len(attempts),
        "no_usable_answer": no_answer,
        "marks_fallbacks": dict(sorted(fallbacks.items())),
        "error_kinds": dict(sorted(errors.items())),
        "partial": _partial_numbers(runs),
    }


def _partial_numbers(runs: list[dict]) -> dict | None:
    """From the probe's finding (a look-alike crop read partial yes): of the
    attempts whose verify REJECTED (valid, a verify score, not accepted), how
    many read ``verify_partial`` yes / no / not at all, and how many
    partial-yes rejects were followed by an accepted attempt in the same run.
    None when no attempt shows a partial check RAN — ``verify_partial``, or a
    fast partial readout that could not be read (``verify_partial_error`` /
    ``verify_partial_readout`` without ``verify_partial``): verify_partial
    off. A partial readout that always failed is "not read", never "off"."""
    logs = [[a for a in r.get("attempt_log") or [] if isinstance(a, dict)] for r in runs]
    if not any(key in a for log in logs for a in log for key in _PARTIAL_RAN):
        return None
    yes = no = absent = followed = 0
    for log in logs:
        for index, attempt in enumerate(log):
            if not (attempt.get("valid") and not attempt.get("accepted")
                    and attempt.get("verify_score") is not None):
                continue
            partial = attempt.get("verify_partial")
            if partial is True:
                yes += 1
                followed += any(a.get("accepted") for a in log[index + 1:])
            elif partial is False:
                no += 1
            else:
                absent += 1
    return {"rejected_yes": yes, "rejected_no": no, "rejected_absent": absent,
            "yes_rate": yes / (yes + no) if yes + no else None,
            "yes_then_accepted": followed}


def _config_order(config: str | None) -> tuple[int, str]:
    """A ``--context`` cell's configuration in ``CONFIGS`` order (an e2e file's None and
    an unknown name after them)."""
    names = list(CONFIGS)
    return (names.index(config), "") if config in names else (len(names), str(config))


def context_rates(path: pathlib.Path) -> dict:
    """``--context``: one file's per-cell rates (hit, wrong box, right "not
    found", errors) — any ``--out`` file of either tool, ``box_mode`` or not
    (the 2026-11-04 ``e2e_guided`` runs have none). A criterion's refine mode
    is its records' (``refine`` / ``refine_mode`` / an older
    ``options_used.refine``), the one value the file holds for it. A
    loop-only file's cell is also keyed by its records' ``config`` (off,
    ask, …, all): its configurations are different runs — guided and
    unguided — never pooled into one rate."""
    tool, data = _gate_file(path)
    records = [r for r in data["records"] if isinstance(r, dict)
               and r.get("status") != "size_mismatch"]

    def refine(record: dict):
        used = record.get("options_used") or {}
        return (_refine_of(tool, record) or used.get("refine")
                or (used.get("boxes") or {}).get("refine"))

    per_criterion: dict[str, set] = {}
    for record in records:
        if refine(record) is not None:
            per_criterion.setdefault(record.get("criterion"), set()).add(refine(record))
    cells: dict[tuple, list[dict]] = {}
    for record in records:
        seen = per_criterion.get(record.get("criterion")) or set()
        mode = next(iter(seen)) if len(seen) == 1 else ("mixed" if seen else "unknown")
        config = str(record.get("config")) if tool == "loop" else None
        cells.setdefault((record.get("criterion"), mode, config), []).append(record)
    out = []
    for (criterion, mode, config), runs in sorted(
            cells.items(), key=lambda c: (str(c[0][0]), c[0][1], _config_order(c[0][2]))):
        ok = [r for r in runs if not _errored(tool, r)]
        present = [r for r in ok if r.get("expected") == "present"]
        absent = [r for r in ok if r.get("expected") == "absent"]
        out.append({
            "criterion": criterion, "refine": mode, "config": config, "runs": len(runs),
            "hit": _rate([bool(r.get("hit")) for r in present]) if present else None,
            "wrong box": _rate([bool(r.get("accepted") and not r.get("hit"))
                                for r in present]) if present else None,
            'right "not found"': _rate([bool(r.get("correct")) for r in absent])
            if absent else None,
            "error": _rate([_errored(tool, r) for r in runs]) if tool == "e2e" else None,
            "present_runs": len(present), "absent_runs": len(absent),
        })
    return {"path": str(path), "tool": tool, "name": _run_name(tool, data), "cells": out}


def _signed(value: float | None) -> str:
    return "n/a" if value is None else format(value, "+.3f")


def print_gate(result: dict, reasoned: GateSide, fast: GateSide,
               context: list[dict] | None = None) -> None:
    """``--gate``'s report: rates, bounds, verdicts and counts. Never a
    record, a page name, a token, a filled sentence or any model text."""
    tool = result["tool"]
    print(f"gate    : boxes.mode fast vs reasoned — {_TOOLS[tool]}; δ (--max-rate-loss) "
          f"{result['max_rate_loss']:g}; paired bootstrap over pairs, stratified by set, "
          f"{result['draws']} draws (seed {result['seed']}), one-sided "
          f"{GROUNDING_GATE_BOUND:.0%} bounds; a check under {GROUNDING_GATE_MIN_PAIRS} pairs "
          "is NOT MEASURED")
    for side in (reasoned, fast):
        for index, (path, name) in enumerate(zip(side.paths, side.names), start=1):
            print(f"  {side.mode:<8} set {index}: {path.parent} ({path.name}; {name})")
        if side.size_mismatch:
            print(f"  {side.mode:<8} {side.size_mismatch} size_mismatch run(s) left out of "
                  "everything")
    header = (f"    {'check':<20}{'reasoned':>10}{'fast':>9}{'Δ':>9}{'5th':>9}{'95th':>9}"
              f"{'pairs':>7}{'runs r/f':>12}  verdict")
    for cell in result["cells"]:
        print(f"\ncell    : {cell['criterion']!r}, refine {cell['refine']}")
        dropped = cell["dropped"]
        if any(dropped):
            print(f"    pairs on one side only, dropped: reasoned {dropped[0]}, fast {dropped[1]}")
        print(header)
        for check in cell["checks"]:
            runs = f"{check['runs'][0]}/{check['runs'][1]}"
            print(f"    {check['check']:<20}{_pct(check['reasoned']):>10}{_pct(check['fast']):>9}"
                  f"{_signed(check['delta']):>9}{_signed(check['lower']):>9}"
                  f"{_signed(check['upper']):>9}{check['pairs']:>7}{runs:>12}  "
                  f"{check['verdict']}")
            if check["per_set"]:
                print("      " + "; ".join(
                    f"set {index + 1}: reasoned {_pct(s['reasoned'])}, fast {_pct(s['fast'])} "
                    f"({s['pairs']} pairs)" for index, s in check["per_set"].items()))
        moved = cell["pairs_worse_better"]
        if moved:
            print("    pairs worse / better under fast (a pair is good in at least "
                  f"{FAILURE_HIT_RATE:.0%} of its runs — the --write-failures rule): "
                  + "; ".join(f"{name} {wb[0]} / {wb[1]}" for name, wb in moved.items()))
        print(f"    mean calls: reasoned {cell['mean_calls'][0]}, fast {cell['mean_calls'][1]}")
    counts = Counter(c["verdict"] for cell in result["cells"] for c in cell["checks"])
    print(f"\nverdict : {result['verdict']} ("
          + ", ".join(f"{v} {counts.get(v, 0)}" for v in (*GATE_EXIT, NOT_MEASURED))
          + f") — exit {GATE_EXIT[result['verdict']]}")
    print("\nnever gating, per side (the matched pairs' runs):")
    for mode, diag in result.get("diagnostics", {}).items():
        print(f"  {mode}: {diag['runs']} run(s), {diag['attempts']} attempt(s); attempt-1 valid "
              f"{_pct(diag['attempt_1_valid_rate'])}, verify pass (accepted of valid attempts) "
              f"{_pct(diag['verify_pass_rate'])}, bbox null {_pct(diag['bbox_null_rate'])}")
        for kind, block in diag["kinds"].items():
            unusable = (f", {block['unusable']} unusable answer(s)" if tool == "loop" else "")
            print(f"    {kind:<15} {block['calls']:>5} call(s), {block['seconds']} s, "
                  f"finish length {_finish_length(kind, block['finish_length'])}, "
                  f"failed {block['failed']}{unusable}")
        print("    attempts told the answer was unusable: "
              + ", ".join(f"{step} {n}" for step, n in diag["no_usable_answer"].items()))
        if diag["marks_fallbacks"]:
            print("    marks fallbacks by template: "
                  + ", ".join(f"{name} ×{n}" for name, n in diag["marks_fallbacks"].items()))
        if diag["landed_on"]:
            print("    wrong boxes landed on: "
                  + ", ".join(f"{name!r} ×{n}" for name, n in diag["landed_on"].items()))
        if diag["error_kinds"]:
            print("    errors: " + ", ".join(f"{kind} ×{n}"
                                            for kind, n in diag["error_kinds"].items()))
        partial = diag["partial"]
        if partial is None:
            print("    verify_partial: not run (verify_partial off)")
        else:
            print(f"    verify_partial on rejected attempts: yes {partial['rejected_yes']}, no "
                  f"{partial['rejected_no']}, not read {partial['rejected_absent']} — partial-yes "
                  f"rate {_pct(partial['yes_rate'])}; a partial-yes reject followed by an "
                  f"accepted attempt in the same run: {partial['yes_then_accepted']} of "
                  f"{partial['rejected_yes']}")
    for entry in context or []:
        print(f"\ncontext — not gated: {entry['path']} ({_TOOLS[entry['tool']]}; {entry['name']})")
        for cell in entry["cells"]:
            error = "" if cell["error"] is None else f", errors {_pct(cell['error'])}"
            right = _pct(cell['right "not found"'])
            config = "" if cell["config"] is None else f", config {cell['config']}"
            print(f"    {cell['criterion']!r}, refine {cell['refine']}{config}: "
                  f"{cell['runs']} run(s); "
                  f"hit {_pct(cell['hit'])}, wrong box {_pct(cell['wrong box'])} "
                  f"({cell['present_runs']} present runs), right \"not found\" {right} "
                  f"({cell['absent_runs']} absent runs){error}")


def run_gate(reasoned_arg: str, fast_arg: str, *, max_rate_loss: float,
             context: str | None = None, draws: int = GROUNDING_GATE_BOOTSTRAP_DRAWS) -> int:
    """``--gate``: read both sides (and the ``--context`` files), refuse
    what cannot be compared, print the gate, and return its exit code."""
    reasoned_paths = [p for p in reasoned_arg.split(",") if p.strip()]
    fast_paths = [p for p in fast_arg.split(",") if p.strip()]
    if len(reasoned_paths) != len(fast_paths):
        raise SystemExit(
            f"--gate: the REASONED side lists {len(reasoned_paths)} set(s) and the FAST side "
            f"{len(fast_paths)} — a set is a position in each comma list")
    reasoned = gate_side("reasoned", reasoned_arg)
    fast = gate_side("fast", fast_arg)
    if reasoned.tool != fast.tool:
        raise SystemExit(f"--gate: the REASONED side is {_TOOLS[reasoned.tool]}, the FAST side "
                         f"{_TOOLS[fast.tool]} — compare files of one tool")
    contexts = [context_rates(pathlib.Path(p.strip()))
                for p in (context or "").split(",") if p.strip()]
    result = box_mode_gate(reasoned.sets, fast.sets, tool=reasoned.tool,
                           max_rate_loss=max_rate_loss, draws=draws)
    result["diagnostics"] = {
        "reasoned": gate_diagnostics(reasoned.tool,
                                     _matched_runs(reasoned.tool, reasoned.sets, fast.sets)),
        "fast": gate_diagnostics(fast.tool, _matched_runs(fast.tool, fast.sets, reasoned.sets)),
    }
    print_gate(result, reasoned, fast, contexts)
    return GATE_EXIT[result["verdict"]]


# ---------------------------------------------------------------------------
# --fit-verify: the fast verify's calibration from the gate's own records
# (ZT-603 phase 5, brief § 4.3) — no model calls
# ---------------------------------------------------------------------------

# Attempt-level metrics: the reliability bins (ECE), the floor on a logged probability.
FIT_VERIFY_BINS = 10
FIT_VERIFY_LOG_FLOOR = 1e-12
FIT_VERIFY_DEFAULT_GROUND_TRUTH = "zt527"
# Why a fast attempt is left out of the fit / check, as the summary counts it.
FIT_VERIFY_LEFT_OUT = ("size_mismatch", "errored", "no_truth", "unrated", "no_box")


def verify_attempts(path: pathlib.Path, truth: dict[str, Truth]) -> tuple[str, list[dict], Counter]:
    """``(tool, attempts, left_out)`` — every fast verify of a FAST-side ``--out`` file (either
    tool's) that was READ and rated, labelled by ``truth`` (``_load_truth``'s): ``{distribution
    (the attempt's raw {"1".."10": p}), accept (1: the attempt's box is a HIT — its centre in
    one of the criterion's truth boxes, the gate's hit rule; 0: a miss, or any box on an
    absent pair), score (the recorded verify_score), calibrated (the record's, or None)}``.
    Left out, counted by ``FIT_VERIFY_LEFT_OUT``: a ``size_mismatch`` or errored run, a pair
    the truth does not name, a verify that was refused or held no mass (``verify_error`` — a
    calibration cannot change its outcome), an attempt without a box.

    Refused (exits): a file of neither tool, a record without ``box_mode``, a REASONED record
    (the fit reads fast-side files), a loop-only record whose ``config`` is not ``off``."""
    tool, data = _gate_file(path)
    attempts: list[dict] = []
    left_out: Counter = Counter()
    for record in data["records"]:
        if not isinstance(record, dict) or "box_mode" not in record:
            raise SystemExit(f"--fit-verify: {path}: a record has no box_mode — a file from before "
                             "ZT-603 phase 4")
        if record["box_mode"] != "fast":
            raise SystemExit(f"--fit-verify: {path} holds a {record['box_mode']!r} record — the fit "
                             "reads the fast verify's readouts: fast-side files only")
        if tool == "loop" and record.get("config") != "off":
            raise SystemExit(f"--fit-verify: {path}: a loop-only record ran configuration "
                             f"{record.get('config')!r}; the verify fit is measured on unguided "
                             "readouts (guided ones reuse that calibration) — run it with "
                             "--configs off")
        if record.get("status") == "size_mismatch":
            left_out["size_mismatch"] += 1
            continue
        if _errored(tool, record):
            left_out["errored"] += 1
            continue
        entry = truth.get(record.get("image")) or {"criteria": {}, "decoys": {}, "absent": []}
        criterion = record.get("criterion")
        absent = criterion in entry.get("absent", ())
        copies = entry["criteria"].get(criterion) or []
        if not absent and not copies:
            left_out["no_truth"] += len([a for a in record.get("attempt_log") or []
                                         if isinstance(a, dict) and a.get("verify_readout")])
            continue
        for attempt in record.get("attempt_log") or []:
            readout = attempt.get("verify_readout") if isinstance(attempt, dict) else None
            if not isinstance(readout, dict):
                continue
            if attempt.get("verify_error") or attempt.get("verify_score") is None:
                left_out["unrated"] += 1
                continue
            box = attempt.get("bbox_px")
            if not box:
                left_out["no_box"] += 1
                continue
            hit = not absent and any(_inside(_centre(box), copy) for copy in copies)
            attempts.append({"distribution": dict(readout["distribution"]), "accept": 1 if hit else 0,
                             "score": attempt["verify_score"], "calibrated": readout.get("calibrated")})
    return tool, attempts, left_out


def _verify_side(arg: str, truth_path: pathlib.Path) -> dict:
    """One ``--fit-verify`` side: its files (a comma list, one tool), their attempts."""
    paths = [pathlib.Path(p.strip()) for p in arg.split(",") if p.strip()]
    if not paths:
        raise SystemExit("--fit-verify: a side names no file")
    truth = _load_truth(truth_path)
    side = {"tool": "", "paths": paths, "attempts": [], "left_out": Counter()}
    for path in paths:
        tool, attempts, left_out = verify_attempts(path, truth)
        if side["tool"] and tool != side["tool"]:
            raise SystemExit(f"--fit-verify: {path} is {_TOOLS[tool]}, the side's other files are "
                             f"{_TOOLS[side['tool']]} — one tool per side")
        side["tool"] = tool
        side["attempts"] += attempts
        side["left_out"] += left_out
    return side


def _verify_readout(distribution: dict) -> Any:
    """A recorded verify readout as ``llm.confidence.rate_readout`` reads one: its renormalised
    ``probs`` by digit, and — what a temperature scales — the log of each seen one (a constant
    shift of the raw logprobs, which a softmax ignores)."""
    probs = {str(int(score) - FAST_SCORE_OFFSET): float(p) for score, p in distribution.items()}
    return SimpleNamespace(probs=probs, logprobs={d: math.log(p) for d, p in probs.items() if p > 0},
                           coverage=1.0, unseen_bound=0.0)


def _accepted(distribution: dict, temperature: float) -> bool:
    """Production's acceptance of the readout under ``temperature`` (its verify score at or
    over the line)."""
    readout = _verify_readout(distribution)
    calibration = None if temperature == 1.0 else SimpleNamespace(temperature=temperature)
    rated = llm_confidence.rate_readout(readout, llm_boxes._verify_fast_pass(), calibration)
    return int(rated["score"]) >= llm_boxes.LLM_BBOX_VERIFY_PASS


def _verify_log_loss(attempts: list[dict], temperature: float) -> float:
    total = 0.0
    for a in attempts:
        q = _accept_q(a, temperature)
        total -= math.log(max(FIT_VERIFY_LOG_FLOOR, q if a["accept"] else 1.0 - q))
    return total / len(attempts)


def _accept_q(attempt: dict, temperature: float) -> float:
    """P(score >= the line) of one attempt, unrounded (the softmax of its digits' logs)."""
    readout = _verify_readout(attempt["distribution"])
    if temperature == 1.0:
        probs = readout.probs
        total = sum(probs.values())
        probs = {d: p / total for d, p in probs.items()} if total > 0 else probs
    else:
        from common.logprobs import softmax_temperature

        probs = softmax_temperature(readout.logprobs, temperature)
    return sum(p for d, p in probs.items() if int(d) + FAST_SCORE_OFFSET >= llm_boxes.LLM_BBOX_VERIFY_PASS)


def fit_verify_temperature(attempts: list[dict]) -> dict | None:
    """The ``confidence.settings.CALIBRATION_TEMPERATURE_GRID`` value with the least log loss of
    ``accept`` under P(score >= the line | T) — the rating's grid (a tie to the one nearest 1).
    None without attempts."""
    if not attempts:
        return None
    losses = {t: _verify_log_loss(attempts, t) for t in CALIBRATION_TEMPERATURE_GRID}
    best = min(CALIBRATION_TEMPERATURE_GRID, key=lambda t: (round(losses[t], 12), abs(math.log(t))))
    return {"temperature": best, "log_loss": round(losses[best], 4),
            "log_loss_raw": round(_verify_log_loss(attempts, 1.0), 4), "n": len(attempts)}


def verify_check(attempts: list[dict], temperature: float) -> dict:
    """One side's attempt-level numbers at ``temperature``: ``n``, ``log_loss``, ``ece``
    (``FIT_VERIFY_BINS`` bins), ``brier`` of P(accept) against the truth, and the band rule's
    acceptance — ``right_boxes`` / ``right_accepted`` (a hit accepted) and ``wrong_boxes`` /
    ``wrong_rejected`` (a miss rejected), counts and rates. Aggregates only."""
    n = len(attempts)
    if not n:
        return {"n": 0}
    qs = [_accept_q(a, temperature) for a in attempts]
    ys = [a["accept"] for a in attempts]
    bins: dict[int, list[int]] = {}
    for i, q in enumerate(qs):
        bins.setdefault(min(FIT_VERIFY_BINS - 1, max(0, int(q * FIT_VERIFY_BINS))), []).append(i)
    ece = sum(len(idx) / n * abs(statistics.fmean(ys[i] for i in idx) - statistics.fmean(qs[i] for i in idx))
              for idx in bins.values())
    accepted = [_accepted(a["distribution"], temperature) for a in attempts]
    right = sum(ys)
    wrong = n - right
    right_accepted = sum(1 for a, y in zip(accepted, ys) if a and y)
    wrong_rejected = sum(1 for a, y in zip(accepted, ys) if not a and not y)
    return {
        "n": n,
        "log_loss": round(_verify_log_loss(attempts, temperature), 4),
        "ece": round(ece, 4),
        "brier": round(statistics.fmean((q - y) ** 2 for q, y in zip(qs, ys)), 4),
        "right_boxes": right,
        "right_accepted": right_accepted,
        "right_accepted_rate": round(right_accepted / right, 4) if right else None,
        "wrong_boxes": wrong,
        "wrong_rejected": wrong_rejected,
        "wrong_rejected_rate": round(wrong_rejected / wrong, 4) if wrong else None,
    }


def fit_verify(fit_arg: str, check_arg: str, truth_sets: str, *,
               ground_truth: str = FIT_VERIFY_DEFAULT_GROUND_TRUTH) -> dict:
    """``--fit-verify FIT CHECK --truth-sets FIT_TRUTH,CHECK_TRUTH``: the temperature fitted on
    FIT's attempts, then checked on CHECK's — raw vs calibrated — and the block for
    ``models.yaml`` (``fast.calibration.verify``). Prints counts and rates only (never a
    record, a page, a criterion or a reason) and returns the summary."""
    truths = [pathlib.Path(p.strip()) for p in (truth_sets or "").split(",") if p.strip()]
    if len(truths) != 2:
        raise SystemExit("--fit-verify needs --truth-sets FIT_TRUTH,CHECK_TRUTH: the truth file of "
                         "each side's set, in that order")
    fit_side = _verify_side(fit_arg, truths[0])
    check_side = _verify_side(check_arg, truths[1])
    fit = fit_verify_temperature(fit_side["attempts"])
    temperature = fit["temperature"] if fit else 1.0
    summary = {
        "fit": fit,
        "sides": {
            name: {"tool": side["tool"], "files": [str(p) for p in side["paths"]],
                   "attempts": len(side["attempts"]),
                   "right_boxes": sum(a["accept"] for a in side["attempts"]),
                   "already_calibrated": sum(1 for a in side["attempts"] if a["calibrated"]),
                   # The recomputed raw rule against each attempt's recorded score (rounded
                   # records: a disagreement is a readout on the line).
                   "raw_rule_disagrees": sum(
                       1 for a in side["attempts"] if a["calibrated"] is None
                       and _accepted(a["distribution"], 1.0)
                       != (a["score"] >= llm_boxes.LLM_BBOX_VERIFY_PASS)),
                   "left_out": {k: side["left_out"].get(k, 0) for k in FIT_VERIFY_LEFT_OUT}}
            for name, side in (("fit", fit_side), ("check", check_side))
        },
        "check": {"raw": verify_check(check_side["attempts"], 1.0),
                  "calibrated": verify_check(check_side["attempts"], temperature)},
        "fit_side": {"raw": verify_check(fit_side["attempts"], 1.0),
                     "calibrated": verify_check(fit_side["attempts"], temperature)},
        "block": None if fit is None else {
            FAST_VERIFY_CALIBRATION: {"temperature": temperature, "n": fit["n"],
                                      "fitted_on": time.strftime("%Y-%m-%d"), "ground_truth": ground_truth}},
    }
    _print_fit_verify(summary)
    return summary


def _print_fit_verify(summary: dict) -> None:
    for name, side in summary["sides"].items():
        left = ", ".join(f"{k} {v}" for k, v in side["left_out"].items() if v) or "none"
        print(f"{name.upper()} ({_TOOLS[side['tool']] if side['tool'] else 'no files'}, "
              f"{len(side['files'])} file(s)): {side['attempts']} rated fast verifies, "
              f"{side['right_boxes']} right boxes; left out: {left}; already calibrated "
              f"{side['already_calibrated']}; raw rule vs the recorded score: "
              f"{side['raw_rule_disagrees']} disagree")
    fit = summary["fit"]
    if fit is None:
        print("\nNo fit: the FIT side holds no rated fast verify with a truth.")
        return
    print(f"\ntemperature {fit['temperature']}: log loss {fit['log_loss']} (raw {fit['log_loss_raw']}) "
          f"on {fit['n']} FIT attempts")
    header = (f"{'':<18}{'n':>6}{'log loss':>10}{'ece':>8}{'brier':>8}{'right accepted':>18}"
              f"{'wrong rejected':>18}")
    for title, block in (("CHECK (holdout)", summary["check"]), ("FIT", summary["fit_side"])):
        print(f"\n{title}:")
        print(header)
        for variant, row in block.items():
            label = "raw" if variant == "raw" else f"calibrated T={fit['temperature']}"
            if not row.get("n"):
                print(f"{label:<18}{0:>6}")
                continue
            accepted = f"{row['right_accepted']}/{row['right_boxes']} ({_pct(row['right_accepted_rate'])})"
            rejected = f"{row['wrong_rejected']}/{row['wrong_boxes']} ({_pct(row['wrong_rejected_rate'])})"
            print(f"{label:<18}{row['n']:>6}{row['log_loss']:>10}{row['ece']:>8}{row['brier']:>8}"
                  f"{accepted:>18}{rejected:>18}")
    leaf = summary["block"][FAST_VERIFY_CALIBRATION]
    fields = ", ".join(f'{k}: "{v}"' if k == "fitted_on" else f"{k}: {v}" for k, v in leaf.items())
    print("\nThe block (merge under the entry's `fast:` in models.yaml, then `docker restart "
          "classifier`; re-run the gate's fast arms before keeping it):\n")
    print("      calibration:")
    print(f"        {FAST_VERIFY_CALIBRATION}: {{{fields}}}")


def main(argv: list[str] | None = None) -> None:
    fixtures = _repo_fixture_dir()
    parser = argparse.ArgumentParser(
        description="Measure the vision model's bounding-box grounding quality.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--images", default=str(fixtures),
        help=f"directory of images, searched recursively (default: {fixtures})",
    )
    parser.add_argument(
        "--criteria", default=None,
        help='JSON: {"file.jpg": ["criterion", ...]} or a flat list applied to '
             "every image (default: the built-in per-fixture criteria)",
    )
    parser.add_argument(
        "--truth", default=None,
        help='JSON: {"file.jpg": {"criteria": {"name": [[x1, y1, x2, y2], ...]}, '
             '"decoys": {"name": [...]}, "absent": ["name", ...]}} in original page '
             "pixels, every copy listed; its criteria and absent names are asked (decoys "
             "never are) and every accepted box is scored against them (hit on any copy, "
             "false accept, IoU, centre error, landed on); an absent pair is right when "
             "no box is accepted, reported apart from the hit rate",
    )
    parser.add_argument(
        "--reference-image", default=None,
        help="an image whose --truth boxes become the examples (one PASS composite "
             "and crop per criterion, from its first box); never measured as its own "
             "candidate",
    )
    parser.add_argument(
        "--references", nargs="+", default=None, metavar="REFERENCE_ID",
        help="stored references (CLASSIFIER_REFERENCE_DIR) to take the examples from, "
             "matched by criterion name",
    )
    parser.add_argument(
        "--references-from-truth", action="store_true",
        help="for each candidate x criterion x repeat, take the example from ONE other page "
             "of --truth with a box for it, outside the candidate's --groups group; rotates "
             "across repeats",
    )
    parser.add_argument(
        "--fail-from-decoys", action="append", default=None, metavar="DECOY=CRITERION",
        help="with --references-from-truth: also show a FAIL example after the PASS one, "
             "the first DECOY box of one other page (outside the candidate's group, its own "
             "rotation) — 'the outlined thing is NOT <criterion>'. CRITERION is exact, or a "
             "case-insensitive substring of exactly one truth criterion. Needs 3 images per "
             "prompt (else PASS only, noted). Repeatable, one decoy per criterion",
    )
    parser.add_argument(
        "--groups", default=None,
        help='JSON {"file.jpg": group}: with --references-from-truth, a page never serves '
             "as the example for a page of its own group (default: only itself is excluded)",
    )
    parser.add_argument(
        "--groups-from-selection", default=None, metavar="SELECTION_JSON",
        help="write the --groups file a test set's selection.json implies (pages[].image -> "
             "its links[].project_id) to --write-groups, and exit — no model call",
    )
    parser.add_argument(
        "--write-groups", default=None, metavar="GROUPS_JSON",
        help="where --groups-from-selection writes",
    )
    parser.add_argument(
        "--subset", default=None,
        help='JSON {"file.jpg": ["criterion", ...]}: ask only these pairs (what '
             "--write-failures writes); images not listed are skipped",
    )
    parser.add_argument(
        "--write-failures", default=None, metavar="SUBSET_JSON",
        help="after the run, write the --subset of pairs whose 'off' runs hit in under "
             # argparse %-formats help: the format's own % is doubled into %%.
             f"{FAILURE_HIT_RATE:.0%}% of their repeats — or, for an absent pair, were right "
             "(no box) in under that share (needs --truth and the off config)",
    )
    parser.add_argument(
        "--configs", default=None,
        help="which calls see the examples, comma-separated: "
             f"{', '.join(CONFIGS)} (default: all five, in either --box-mode)",
    )
    parser.add_argument(
        "--box-mode", choices=BOX_MODES, default=DEFAULT_BOX_MODE,
        help="the loop's own mode (options.boxes.mode): reasoned (default), or fast — "
             "reasoning off on --model, which needs a fast block in models.yaml; either is "
             "shown the examples per --configs (a file for --gate or --fit-verify needs "
             "--configs off: both measure the unguided loop)",
    )
    parser.add_argument(
        "--gate", nargs=2, default=None, metavar=("REASONED", "FAST"),
        help="compare two sides' --out files (comma lists, one file per set, the same order "
             "on both sides; files of one tool — this one or reference_box_assess.py): is "
             "boxes.mode fast shown no worse than reasoned? Prints the gate and exits 0 PASS, "
             "1 FAIL, 2 INCONCLUSIVE; runs no model",
    )
    parser.add_argument(
        "--fit-verify", nargs=2, default=None, metavar=("FIT", "CHECK"),
        help="fit models.yaml fast.calibration.verify — the box loop's fast verify readout's "
             "temperature — from FAST-side --out files (comma lists, one tool per side; this "
             "tool's or reference_box_assess.py's): the log loss of 'the box is a hit' under "
             "P(score >= CLASSIFIER_LLM_BBOX_VERIFY_PASS | T) on FIT's attempts, checked on "
             "CHECK's (log loss, ECE, Brier, right boxes accepted, wrong ones rejected, raw vs "
             "calibrated); needs --truth-sets; prints counts and rates and the block, runs no model",
    )
    parser.add_argument(
        "--truth-sets", default=None, metavar="FIT_TRUTH,CHECK_TRUTH",
        help="with --fit-verify: each side's truth file (--truth's shape), in that order",
    )
    parser.add_argument(
        "--ground-truth", default=FIT_VERIFY_DEFAULT_GROUND_TRUTH,
        help="with --fit-verify: the block's ground_truth "
             f"(default {FIT_VERIFY_DEFAULT_GROUND_TRUTH})",
    )
    parser.add_argument(
        "--max-rate-loss", type=float, default=None, metavar="DELTA",
        help="with --gate: the tolerance δ a fast rate may be worse by "
             f"(default {GROUNDING_GATE_MAX_RATE_LOSS:g})",
    )
    parser.add_argument(
        "--context", default=None, metavar="FILE[,FILE...]",
        help="with --gate: --out files printed beside the verdict as 'context — not "
             "gated' (box_mode not required: the 2026-11-04 e2e_guided runs)",
    )
    parser.add_argument(
        "--verify-images", choices=("crop", "composite"), default="crop",
        help="what a guided verify is shown (the verify and all configs): crop, the "
             "examples' region crops as the service does (default), or composite, the "
             "same composites the ask is shown",
    )
    parser.add_argument(
        "--refine-mode", choices=("grid", "marks"),
        default="marks" if LLM_BBOX_REFINE_MODE == "marks" else "grid",
        help="how the refine pass asks: grid, or marks — the OCR lines in the window "
             "numbered (each image OCR'd once); default: CLASSIFIER_LLM_BBOX_REFINE_MODE",
    )
    parser.add_argument(
        "--reference-text", action=argparse.BooleanOptionalAction, default=REFERENCE_BOX_TEXT,
        help="quote each example's region text in its caption (OCR'd as the service does); "
             "default: CLASSIFIER_REFERENCE_BOX_TEXT",
    )
    parser.add_argument(
        "--verify-partial", action=argparse.BooleanOptionalAction,
        default=LLM_BBOX_VERIFY_PARTIAL,
        help="the verify also answers 'partial' (the crop cut the feature off); a rejected "
             "partial crop's retry says 'same place, larger'; default: "
             "CLASSIFIER_LLM_BBOX_VERIFY_PARTIAL",
    )
    parser.add_argument(
        "--verify-min-span", type=float, default=LLM_BBOX_VERIFY_MIN_SPAN, metavar="F",
        help="grow the verify crop to at least F (0-1) of the page on each axis; default: "
             "CLASSIFIER_LLM_BBOX_VERIFY_MIN_SPAN",
    )
    parser.add_argument(
        "--repeats", type=int, default=5,
        help="runs per image x criterion x configuration (default: 5 — the model "
             "samples at temperature 1.0)",
    )
    parser.add_argument(
        "--attempts", type=int, default=LLM_BBOX_MAX_ATTEMPTS,
        help=f"loop attempts per criterion (default: {LLM_BBOX_MAX_ATTEMPTS})",
    )
    parser.add_argument(
        "--model", default=None,
        help="registry model id to measure (models.yaml / GET /models; default: the "
             "registry default). Must be a vision model.",
    )
    parser.add_argument("--out", default=None, help="write the full JSON report here")
    args = parser.parse_args(argv)
    if args.gate is None and (args.context or args.max_rate_loss is not None):
        parser.error("--context and --max-rate-loss only go with --gate")
    if args.fit_verify is None and (args.truth_sets
                                    or args.ground_truth != FIT_VERIFY_DEFAULT_GROUND_TRUTH):
        parser.error("--truth-sets and --ground-truth only go with --fit-verify")
    if args.fit_verify is not None:
        if args.gate is not None:
            parser.error("--fit-verify and --gate are separate runs")
        if not args.truth_sets:
            parser.error("--fit-verify needs --truth-sets FIT_TRUTH,CHECK_TRUTH")
        fit_verify(args.fit_verify[0], args.fit_verify[1], args.truth_sets,
                   ground_truth=args.ground_truth)
        return
    if args.gate is not None:
        delta = GROUNDING_GATE_MAX_RATE_LOSS if args.max_rate_loss is None else args.max_rate_loss
        if not 0.0 <= delta < 1.0:
            parser.error("--max-rate-loss is a rate difference, 0 to under 1")
        raise SystemExit(run_gate(args.gate[0], args.gate[1], max_rate_loss=delta,
                                  context=args.context))
    if args.repeats < 1:
        parser.error("--repeats must be at least 1")
    if not 0.0 <= args.verify_min_span <= 1.0:
        parser.error("--verify-min-span is a fraction of the page, 0-1")
    if bool(args.groups_from_selection) != bool(args.write_groups):
        parser.error("--groups-from-selection and --write-groups go together")
    if args.groups_from_selection:
        groups = _groups_from_selection(pathlib.Path(args.groups_from_selection))
        pathlib.Path(args.write_groups).write_text(json.dumps(groups, indent=2),
                                                   encoding="utf-8")
        projects = {str(g) for v in groups.values() for g in (v if isinstance(v, list) else [v])}
        print(f"wrote {args.write_groups}: {len(groups)} page(s) in {len(projects)} group(s)")
        return
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
