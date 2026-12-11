"""Shared deterministic datasets and constants for the OpsPulse benchmark app."""

from __future__ import annotations

REGION_METRICS: dict[str, tuple[str, str, str]] = {
    "all": ("$4.82M", "18,420", "Healthy (4/4 regions)"),
    "na": ("$2.15M", "8,110", "Healthy (NA nominal)"),
    "eu": ("$1.64M", "6,290", "Healthy (EU nominal)"),
    "apac": ("$1.03M", "4,020", "Watch (APAC latency +4ms)"),
}

METRIC_LABELS: dict[str, str] = {
    "revenue": "Quarterly Revenue ($K)",
    "latency": "P95 API Latency (ms)",
    "conversion": "Checkout Conversion (%)",
}

SEGMENT_MULTIPLIER: dict[str, float] = {
    "all": 1.0,
    "enterprise": 1.35,
    "smb": 0.75,
}

METRIC_BASE: dict[str, list[float]] = {
    "revenue": [120.0, 128.0, 134.0],
    "latency": [42.0, 38.0, 51.0],
    "conversion": [3.2, 4.1, 2.7],
}

SERIES_NAMES = ("North America", "Europe", "APAC")

CATALOG: tuple[tuple[str, str, int], ...] = tuple(
    (
        f"SKU-{1000 + idx}",
        ("west", "east", "central")[idx % 3],
        (idx * 11 + 7) % 100,
    )
    for idx in range(25)
)

PM_REGIONS: tuple[str, ...] = ("na", "eu", "apac", "latam")
PM_INITIAL_VALUES: tuple[str, ...] = ("na", "eu", "apac")
