# Git workflow

- **Work on `dev`.** Commit to the shared `dev` branch as you go. There is no pull request per change.
- **One pull request per milestone.** When a milestone is ready, open one pull request from `dev` to `main`.
- **CI runs on pull requests to `main` only** (`.github/workflows/tests.yml`: lint, architecture rules, types,
  tests). Pushes to `dev` don't trigger it, so run the checks in [Testing](testing.md) locally before you
  push.
- After the milestone merges, `dev` carries on from `main`.

