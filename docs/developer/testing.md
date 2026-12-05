# Testing

CI runs these on every pull request to `main` (`.github/workflows/tests.yml`); run the same before you open one:

```sh
uv run ruff check src tests     # lint
uv run lint-imports             # architecture rules (see import-rules.md)
uv run mypy                     # types
QT_QPA_PLATFORM=offscreen uv run pytest -q
```

## What the tests use

- **Generated media.** The `media` fixture in `tests/conftest.py` builds a small song (a kick every 0.5 s =
  120 BPM), horizontal, square, vertical and rotated clips, a clip with its own sound, a clip with visual
  impacts every 0.5 s and a logo, all with FFmpeg's test sources. No real media is checked in.
- **A private cache.** `EZMVM_CACHE_DIR` points at a temporary folder for the whole run.
- **Qt offscreen.** GUI tests set `QT_QPA_PLATFORM=offscreen` and skip when PySide6 or Qt's system libraries
  are missing. Export tests skip where OpenTimelineIO isn't installed (Intel Macs).
- **No files for timeline logic.** Timeline resolution reads clip facts through a `FootageCatalog`, so tests
  can pass made-up clips instead of real files (see `tests/test_footage_catalog.py`).

Prefer testing behaviour in the Qt-free layers (`ezmvm.edit`, `ezmvm.app`, the timeline pipeline) and keep GUI
tests to wiring and round trips.

## Goldens

`tests/goldens/` holds characterization tests that pin down what the code does today, so it can be
restructured without changing behaviour:

| Folder | What it pins |
|---|---|
| `projects/` | Fixture project files, one per feature (variety toggles, patterns, follows, meters, effects...); clip paths name the `media` fixture's files |
| `timelines/` | Each fixture resolved with a fixed 120 BPM beat list, with and without footage: `describe()` text (`.txt`) and every shot and slot field (`.json`) |
| `project_files/` | Each fixture, [`docs/examples/projects/choreography.toml`](../examples/projects/choreography.toml) and the new-project template, loaded and saved |
| `render_plans/` | The FFmpeg command lines and filter graphs a render runs |

A refactor must leave every golden unchanged. When a change in behaviour is intended:

```sh
uv run pytest --update-goldens
git diff tests/goldens      # review every change, and mention it in the pull request
```

`tests/golden_dump.py` produces the stable text dumps (with numbers rounded) the goldens compare.

## Adding a feature

1. Add or extend a test first; for timeline behaviour, consider a new fixture in `tests/goldens/projects/`.
2. Keep new logic out of the GUI and CLI so it can be tested without them.
3. If a golden changes, make sure the change is the one you meant.
