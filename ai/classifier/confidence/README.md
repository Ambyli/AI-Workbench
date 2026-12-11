# `confidence`

detail.confidence and the headline confidence: signals and band mass from a measured distribution, the headline rule (stated until a fitted calibration says otherwise), the calibration signal. A readout's rating (rate_readout, mean_readouts), rating_unit and the guided reasoned mean (mean_stated) are still llm.confidence's.

## Modules

| Module | What it holds |
|---|---|
| `assessment.py` | detail.confidence for one scoring answer: the signals and band mass of a measured distribution (signals, band_mass, BLOCK_KEYS), assess / _measured (the headline rule: stated until a fitted calibration says otherwise), combined_answer, signal_value (a calibration signal's 0-1 value). Also here: the isotonic fit / apply (fit_isotonic, apply) and mixture (a guided mean's mixed distribution). A readout's rating (rate_readout, mean_readouts), rating_unit and mean_stated stay in llm.confidence. |
| `settings.py` | The temperature-calibration grid the bin scripts fit on (CALIBRATION_TEMPERATURE_*). |
| `wording.py` | CONFIDENCE_POOLED_STATED_NOTE and REFERENCE_CALIBRATION_UNGUIDED (the 'unguided' calibration mark the guided scoring call and the box loop's verify write). |

## Environment variables

None.

## Rules

- An llm result's headline confidence stays the model's STATED number until its entry's confidence.calibration is fitted and headline: calibrated is set; how confidence is measured is a per-entry knob, never a model-name branch
