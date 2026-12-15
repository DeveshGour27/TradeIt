"""Reproduce the classroom experiment with no external market or AI services."""

import json
import platform
import statistics
import time
from hashlib import sha256

import numpy as np

from src.studio.analytics import Grid, demo_bars, optimize

bars = demo_bars("RELIANCE.NS")
grid = Grid()
times = []
for _ in range(5):
    start = time.perf_counter()
    result = optimize(bars, grid)
    times.append(round(1000 * (time.perf_counter() - start), 2))
print(
    json.dumps(
        dict(
            source="Synthetic demo, RELIANCE.NS seed",
            python=platform.python_version(),
            numpy=np.__version__,
            digest=sha256(json.dumps(bars, sort_keys=True).encode()).hexdigest(),
            grid=grid.model_dump(),
            combinations=len(grid.params()),
            folds=result["folds"],
            scores=result["scores"],
            warnings=result["warnings"],
            runtime_ms=times,
            median_ms=statistics.median(times),
        ),
        indent=2,
    )
)
