"""The classifier's entry points into the ai/detector service (detector.client: is_configured /
status / stats_block / detect_page, on top of common.detector.client — the HTTP client itself)
and its settings (detector.settings: DETECTOR_URL is read there at call time, the other three are
imported by name).
"""
