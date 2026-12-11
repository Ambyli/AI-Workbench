"""Every OpenCV detector's measurement parameters and verdict cut points (CV_*, BLUR_*, EXPOSURE_*),
the region extraction limits, the name-match cutoff.
"""

from __future__ import annotations

# These determine PASS/FAIL for the deterministic CV checks that run before
# the LLM call.  Raise BLUR_THRESHOLD to be stricter about sharpness;
# widen EXPOSURE_LOW/HIGH to accept a broader range of lighting conditions.
BLUR_THRESHOLD: float = 100.0   # Laplacian variance below this → blurry → FAIL
# The sharpness score rises linearly to 10 at this multiple of BLUR_THRESHOLD
# (reported as detail.thresholds.full_score_at).
BLUR_FULL_SCORE_MULTIPLE: float = 3.0
EXPOSURE_LOW: float = 30.0      # Mean pixel intensity below this → underexposed → FAIL
EXPOSURE_HIGH: float = 220.0    # Mean pixel intensity above this → overexposed → FAIL

# Three kinds of number live in a detector. The MEASUREMENT parameters — which
# hues count as green, how big a blue blob must be, the Haar cascade's search
# settings, the text block size, the area and texture floors — are here,
# because they are what an operator retunes for a new site or camera. The
# VERDICT CUT POINTS — the ratio above which a detector PASSes and from which
# it is MARGINAL, the face detector's count CV_FACE_PASS_MIN_COUNT — are here
# too, because every result REPORTS them (detail.thresholds): the scoring
# branch and the report read the same constant, so a result can never state a
# threshold the detector does not use. The CURVE SHAPE between the cut points
# (the slopes, and the confidence formulas) stays inside each detector next to
# the docstring that explains it; it is never reported, and it is the
# detector's definition, not its configuration.
#
# Coverage cut points: PASS when the ratio is above *_PASS_ABOVE, MARGINAL
# from *_MARGINAL_FROM up to it, FAIL below. The ratio is the detector's
# headline metric (green_ratio, sky_ratio of the top band, water_ratio,
# dense_block_ratio).
CV_VEGETATION_PASS_ABOVE: float = 0.15
CV_VEGETATION_MARGINAL_FROM: float = 0.05
CV_SKY_PASS_ABOVE: float = 0.60
CV_SKY_MARGINAL_FROM: float = 0.30
CV_WATER_PASS_ABOVE: float = 0.15
CV_WATER_MARGINAL_FROM: float = 0.05
CV_TEXT_PASS_ABOVE: float = 0.10
CV_TEXT_MARGINAL_FROM: float = 0.03
# detect_faces PASSes (strict pass) or is MARGINAL (loose pass) at this many
# faces or more.
CV_FACE_PASS_MIN_COUNT: int = 1

# detect_vegetation — HSV range for "green" (H 35-85 covers grass through
# conifer) and the open/close kernel that removes speckle from the mask.
CV_VEGETATION_HSV_LOWER: tuple[int, int, int] = (35, 40, 40)
CV_VEGETATION_HSV_UPPER: tuple[int, int, int] = (85, 255, 255)
CV_VEGETATION_MORPH_KERNEL: int = 5

# detect_sky — only the top CV_SKY_TOP_FRACTION of the page is examined; clear
# sky is the blue range, overcast sky is low-saturation bright grey.
CV_SKY_TOP_FRACTION: float = 0.35
CV_SKY_BLUE_HSV_LOWER: tuple[int, int, int] = (100, 30, 100)
CV_SKY_BLUE_HSV_UPPER: tuple[int, int, int] = (130, 200, 255)
CV_SKY_GREY_HSV_LOWER: tuple[int, int, int] = (0, 0, 150)
CV_SKY_GREY_HSV_UPPER: tuple[int, int, int] = (179, 60, 255)

# detect_faces — Haar cascade search settings. The strict pass
# (MIN_NEIGHBORS_HIGH) decides PASS; the loose pass (MIN_NEIGHBORS_LOW) only
# runs when the strict one found nothing and can at best reach MARGINAL.
CV_FACE_SCALE_FACTOR: float = 1.05
CV_FACE_MIN_NEIGHBORS_HIGH: int = 5
CV_FACE_MIN_NEIGHBORS_LOW: int = 3
CV_FACE_MIN_SIZE: tuple[int, int] = (30, 30)

# detect_water — the blue/teal range, the contour area (in working-image
# pixels) below which a blue blob is ignored, and the Laplacian variance a
# blob must stay UNDER to count as flat water rather than a blue car.
CV_WATER_HSV_LOWER: tuple[int, int, int] = (90, 40, 40)
CV_WATER_HSV_UPPER: tuple[int, int, int] = (130, 255, 255)
CV_WATER_MIN_CONTOUR_AREA_PX: int = 500
CV_WATER_MAX_TEXTURE_VARIANCE: float = 200.0

# detect_text — Sobel magnitude threshold for an "edge" pixel, the square
# block size the page is gridded into, and the fraction of edge pixels a block
# needs to count as text. CV_TEXT_MERGE_KERNEL closes one-cell gaps (the space
# between two words) before adjacent hot blocks are merged into one box, and
# a merged block smaller than CV_TEXT_MIN_BLOCKS cells is dropped as a stray
# high-contrast edge.
CV_TEXT_EDGE_THRESHOLD: int = 50
CV_TEXT_BLOCK_SIZE: int = 32
CV_TEXT_BLOCK_DENSITY: float = 0.35
CV_TEXT_MERGE_KERNEL: tuple[int, int] = (2, 3)
CV_TEXT_MIN_BLOCKS: int = 2

# Region extraction shared by the mask-based detectors. Detectors already
# compute masks and contours to produce their scores; these control how much
# of that becomes a region rather than being discarded.
# CV_REGION_MIN_AREA_FRAC drops specks: a contour under this fraction of the
# image is noise in the mask, not a finding worth drawing.
# CV_REGION_MAX_PER_DETECTOR bounds a pathological mask (a photo of a hedge
# can produce thousands of contours) so one criterion cannot fill the layer.
# CV_REGION_POLY_EPSILON_FRAC is the approxPolyDP tolerance as a fraction of
# the contour's perimeter — higher means fewer, straighter vertices.
CV_REGION_MIN_AREA_FRAC: float = 0.002
CV_REGION_MAX_PER_DETECTOR: int = 40
CV_REGION_POLY_EPSILON_FRAC: float = 0.01

# How close a `cv` criterion name must be to a registered detector alias for
# `get_detector` to treat it as that detector (difflib ratio, 0-1). 0.8 lets
# typos and small variants through — "has textt" → "has text", "exposed" →
# "is exposed", "has a pool" → "has pool" — while unrelated names fall
# through to the detector service / LLM as they should. The old 0.6 mapped
# "has solar panels" → "has plants", "has meter" → "has water", "has bicycle"
# → "has faces", "has car" → "has water": wrong detector, wrong answer,
# silently. Do not lower it without checking those pairs.
CV_NAME_FUZZY_CUTOFF: float = 0.8
