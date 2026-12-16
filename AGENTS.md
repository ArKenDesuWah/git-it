# gitit — Project Agent Instructions

This file captures `gitit`-specific architecture boundaries, commands, and contracts. Follow the user's global playbook for general collaboration, Git safety, and communication rules.

## Project Identity

- **Package / CLI**: `gitit` (Python `>=3.11`, managed with `uv`, built with `hatchling`)
- **Purpose**: Interactive Git CLI integrating Conventional Commits (with required lowercase scope) and Gitmoji, plus GitHub Clone / Publish and `uv` project scaffolding.
- **Entrypoint**: `gitit.cli:main` (`gitit.main:main` kept as a thin compatibility wrapper; `python -m gitit` via `gitit.__main__`).

## Module Seams (`src/gitit/`)

- `cli.py` — `argparse` CLI surface (`gitit`, `--help`, `--version`, `gitit config [--init]`, `gitit log [-n|--all|--type|--search|--plain]`) and top-level error/exit-code handling.
- `workflows.py` — Interactive workflow orchestration; depends on `Prompter`, `GitClient`, `GitHubService`, and `ConfigSnapshot` via injection.
- `git_ops.py` — All `git` and `uv` subprocess execution, `--porcelain=v1 -z -uall` parsing, index synchronization (`sync_staging`), upstream/commit state checks, safe pull/push. Never calls `sys.exit()`.
- `commit_rules.py` — Canonical `COMMIT_TYPES` list (kept in sync with `cliff.toml`), scope normalization/validation (required lowercase), and Conventional Commit formatting.
- `config.py` — `python-dotenv` loading (`process env > ./.env > ~/.config/gitit/.env > legacy ~/.env`) without mutating `os.environ`, placeholder filtering, and `.env` template creation.
- `github_api.py` — Stdlib `urllib` GitHub REST client with injectable `opener` for tests, 401 anonymous fallback, and repo creation.
- `ui.py` — `Prompter` protocol and `QuestionaryUI` adapter isolating `questionary` / terminal details and centralized zh-Hant labels.

## Core Contracts & Invariants

1. **Zero-memorization UX**: Plain `gitit` must act as a context-aware interactive hub exposing all core capabilities (Commit, Push, Publish, Log with interactive filtering, Config, Clone, Create Project) without requiring users to remember subcommands or flags. Subcommands (`gitit log`, `gitit config`) remain optional shortcuts.
2. **Commit format**: `<gitmoji> <type>(<scope>): <description>` with a required, lowercase conceptual scope. Initial commits suggest defaults (`🎉 init(init): initial commit`) without locking the type.
3. **Git safety**: Never use shell string commands, force push, destructive reset, or automatic rebase. Refuse Publish on 0-commit repositories. Unchecking a previously staged file must unstage it (`git reset HEAD --` or `git rm --cached --` when no `HEAD`).
4. **Config**: Check `GITHUB_TOKEN` on demand (Clone / Publish only). Never print raw tokens in logs or `gitit config`.
5. **Tests at seams**: Keep tests in `tests/` targeting public module interfaces (`commit_rules`, `config`, `git_ops`, `github_api`, `workflows`, `cli`) using real `tmp_path` Git repos and fake UI/HTTP adapters.

## Canonical Validation Commands

```bash
uv sync --locked --dev
uv run ruff check .
uv run ruff format --check .
uv run pytest -v
uv run python -m compileall -q src tests
```
