# Architecture rules (import-linter)

The layering in [Architecture](architecture.md) is checked by
[import-linter](https://import-linter.readthedocs.io). The contracts live in `pyproject.toml` under
`[tool.importlinter]`, and CI runs them on every pull request to `main`. Run them yourself with:

```sh
uv run lint-imports
```

`include_external_packages = true`, so contracts can forbid third-party modules (PySide6, tomllib,
subprocess) as well as our own.

## The contracts

| Contract | Source modules | Forbidden | Why |
|---|---|---|---|
| The core never depends on Qt, the GUI or the CLI | everything except `cli` and `gui` | `PySide6`, `ezmvm.gui`, `ezmvm.cli` | The CLI and GUI are thin front ends; all behaviour must be testable without Qt |
| Timeline resolution reads clip files only through a FootageCatalog | `footage`, `timeline`, `autofill`, `clipsync`, `effects`, `edit`, `grid`, `framing`, `choreography` | `ezmvm.media`, `ezmvm.scenes`, `ezmvm.clip_analysis`, `ezmvm.render`, `subprocess` | Resolution stays pure and fast to test; tests pass a fake catalog instead of real files |
| The choreography model knows nothing about files or TOML | `choreography` | `ezmvm.storage`, `ezmvm.config`, `ezmvm.app`, `tomllib`, `tomli`, `tomli_w` | Reading and writing files is `storage`'s job |
| Auto-fill is a part the resolver uses, never the other way round | `autofill` | `ezmvm.timeline.resolve`, `ezmvm.timeline.pipeline`, `ezmvm.edit`, `ezmvm.render` | Keeps the dependency one-way |
| The application layer sits on top: the domain never imports it | the domain packages and `render`, `export` | `ezmvm.app` | |
| GUI editors and dialogs never import the main window | `gui.widgets`, `gui.settings_tabs`, `gui.timeline_editor`, `gui.effects_editor`, `gui.pattern_editor`, `gui.clip_beats`, `gui.scene_split`, `gui.section_suggest` | `ezmvm.gui.app` | Shared widgets live in `ezmvm.gui.widgets` |

## Adding a module

A new core package should be added to the source lists of the contracts it belongs under (at least the
first, and usually "the domain never imports the application layer"). A new GUI editor or dialog goes in
the last contract's list. When a contract fails, move the code to the layer that may own the dependency
rather than loosening the rule.

## Other checks

CI also runs `ruff check src tests` (line length 120; rules E4, E7, E9, F) and `mypy` over `src/ezmvm`.
See [Testing](testing.md).
