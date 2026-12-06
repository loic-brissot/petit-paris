# Pipeline

Python data pipeline (uv). Ingests open data, bakes tiles and timelines into `out/`.

```bash
uv sync
uv run pytest
```

Conventions (CRS, world origin, tile grid) live in `src/petit_paris/geo.py`.
