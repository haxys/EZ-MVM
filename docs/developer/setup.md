# Development setup

```sh
uv sync --all-extras    # the app, librosa, and the dev tools (pytest, ruff, import-linter, mypy)
uv run ezmvm --help
uv run ezmvm-gui
```

The `dev` dependency group (pytest, ruff, import-linter, mypy) is installed by `uv sync` by default; the
install scripts skip it with `--no-dev`. Plain `uv sync --extra gui` is enough for everything but the
`librosa` detector.

On Linux without a desktop (a container or CI), the GUI tests need Qt's system libraries:

```sh
sudo apt-get install libegl1 libxkbcommon0 libfontconfig1 libgl1
```

Without them `tests/test_gui*.py` are skipped rather than failed, so check the summary line.

Useful environment variables while developing: `EZMVM_FFMPEG` (another FFmpeg binary), `EZMVM_CACHE_DIR`
(the test suite points this at a temporary folder so it never touches your real cache),
`EZMVM_RENDER_CACHE_GB` and `EZMVM_PATTERNS`.

Next: [Architecture](architecture.md), [Testing](testing.md), [Git workflow](git-workflow.md).
