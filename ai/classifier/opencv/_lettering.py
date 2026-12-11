"""The lettering detector (text-like edge blocks): detect_text."""

from __future__ import annotations

import cv2
import numpy as np

from opencv import _masking
from opencv.measurement import DetectorSpec, Measurement, cv_result, describes
from opencv.settings import (
    CV_REGION_MAX_PER_DETECTOR,
    CV_TEXT_BLOCK_DENSITY,
    CV_TEXT_BLOCK_SIZE,
    CV_TEXT_EDGE_THRESHOLD,
    CV_TEXT_MARGINAL_FROM,
    CV_TEXT_MERGE_KERNEL,
    CV_TEXT_MIN_BLOCKS,
    CV_TEXT_PASS_ABOVE,
)
from opencv.wording import _COVERAGE_THRESHOLDS
from scoring.settings import SCORE_HI, SCORE_LO
from service.log import logger


@describes(DetectorSpec(
    technique="Sobel edge density per block",
    metric="dense_block_ratio",
    measurements={
        "dense_block_ratio": Measurement("ratio", "Share of blocks whose edge density is above block_density"),
        "dense_blocks_count": Measurement("count", "Blocks above block_density"),
        "total_blocks_count": Measurement("count", "Blocks the page was divided into"),
        "text_regions_count": Measurement("count", "Merged text regions returned as boxes"),
    },
    thresholds=_COVERAGE_THRESHOLDS,
    parameters=("block_px", "block_density", "edge_threshold", "min_blocks_per_region"),
    regions="boxes around merged runs of dense blocks — roughly one per paragraph or column",
))
def detect_text(image) -> dict:
    """Detect text regions via Sobel edge density analysis.

    Text produces characteristically high edge density in small localised
    blocks (due to letter strokes).  Divides the image into 32×32 blocks
    and counts those with >35% edge density.

    Score mapping:
        >10% of blocks high-density → PASS  (score 7-10)
        3-10%                       → MARGINAL (score 4-6)
        <3%                         → FAIL  (score 1-3)
    """
    logger.debug("detect_text: image shape=%s", image.shape)

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    sx = cv2.Sobel(gray, cv2.CV_64F, 1, 0, ksize=3)
    sy = cv2.Sobel(gray, cv2.CV_64F, 0, 1, ksize=3)
    magnitude = np.sqrt(sx ** 2 + sy ** 2)
    _, edges = cv2.threshold(magnitude, CV_TEXT_EDGE_THRESHOLD, 255, cv2.THRESH_BINARY)

    block = CV_TEXT_BLOCK_SIZE
    h, w = edges.shape
    # A grid of the same block×block cells the score counts, so the regions and the
    # score can never describe different things. Adjacent hot cells are then
    # merged into rectangles by connected components — one box per paragraph
    # or column, rather than one per 32-px tile.
    rows = (h + block - 1) // block
    cols = (w + block - 1) // block
    grid = np.zeros((rows, cols), dtype=np.uint8)

    total_blocks, high_density_blocks = 0, 0
    for row in range(rows):
        for col in range(cols):
            y, x = row * block, col * block
            tile = edges[y:y + block, x:x + block]
            if tile.size == 0:
                continue
            total_blocks += 1
            if np.count_nonzero(tile) / tile.size > CV_TEXT_BLOCK_DENSITY:
                high_density_blocks += 1
                grid[row, col] = 255

    ratio = high_density_blocks / total_blocks if total_blocks > 0 else 0.0

    regions: list[dict] = []
    if high_density_blocks:
        # Close one-cell gaps (the space between two words) before merging so
        # a line of text is one box rather than a row of them.
        merged = cv2.morphologyEx(grid, cv2.MORPH_CLOSE, np.ones(CV_TEXT_MERGE_KERNEL, np.uint8))
        count, _, stats, _ = cv2.connectedComponentsWithStats(merged, connectivity=8)
        blobs = []
        for i in range(1, count):  # 0 is the background
            bx, by, bw, bh, cells = stats[i]
            if cells < CV_TEXT_MIN_BLOCKS:
                continue  # a stray high-contrast edge, not a block of text
            blobs.append((cells, bx, by, bw, bh))
        blobs.sort(key=lambda b: -b[0])
        regions = [
            _masking._box_region(
                bx * block, by * block,
                min(bw * block, w - bx * block), min(bh * block, h - by * block),
                score=round(cells / (total_blocks or 1), 5), blocks=int(cells),
            )
            for cells, bx, by, bw, bh in blobs[:CV_REGION_MAX_PER_DETECTOR]
        ]

    if ratio > CV_TEXT_PASS_ABOVE:
        score = min(SCORE_HI, int(7 + (ratio - CV_TEXT_PASS_ABOVE) / 0.05))
        verdict, confidence = "PASS", min(85, int(65 + ratio * 150))
    elif ratio >= CV_TEXT_MARGINAL_FROM:
        score = int(4 + (ratio - CV_TEXT_MARGINAL_FROM) / 0.023)
        verdict, confidence = "MARGINAL", 60
    else:
        score = max(SCORE_LO, int(ratio / CV_TEXT_MARGINAL_FROM * 3))
        verdict, confidence = "FAIL", 75

    result = cv_result(
        detector="detect_text",
        score=score, verdict=verdict, confidence=confidence,
        reason=(f"High-density edge blocks: {high_density_blocks}/{total_blocks} "
                f"({ratio:.1%})"),
        metric="dense_block_ratio",
        measurements={
            "dense_block_ratio": ratio,
            "dense_blocks_count": high_density_blocks,
            "total_blocks_count": total_blocks,
            "text_regions_count": len(regions),
        },
        thresholds={"pass_above": CV_TEXT_PASS_ABOVE, "marginal_from": CV_TEXT_MARGINAL_FROM},
        parameters={
            "block_px": CV_TEXT_BLOCK_SIZE,
            "block_density": CV_TEXT_BLOCK_DENSITY,
            "edge_threshold": CV_TEXT_EDGE_THRESHOLD,
            "min_blocks_per_region": CV_TEXT_MIN_BLOCKS,
        },
        regions=regions,
    )
    logger.debug("detect_text: returning score=%s verdict=%s ratio=%.3f regions=%d",
                 score, verdict, ratio, len(regions))
    return result
