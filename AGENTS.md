# gitit — Project Agent Instructions

This file captures `gitit`-specific architecture boundaries, commands, and contracts. Follow the user's global playbook for general collaboration, Git safety, and communication rules.

## Project Identity

- **Package / CLI**: `gitit` (Python `>=3.11`, managed with `uv`, built with `hatchling`)
- **Purpose**: Single-command ("get it done") interactive dev foundation CLI integrating multi-type Project Init, Git / GitHub workflows (Conventional Commits with required lowercase scope + Gitmoji), and Python (`uv`) management.
- **Entrypoint**: `gitit.cli:main` (`gitit.main:main` kept as a thin compatibility wrapper; `python -m gitit` via `gitit.__main__`).

## Module Seams (`src/gitit/`)

- `cli.py` — `argparse` CLI surface (`gitit`, `--help`, `--version`, `gitit init`, `gitit config [--init]`, `gitit log [-n|--all|--type|--search|--plain]`) and top-level error/exit-code handling.
- `workflows.py` — Interactive workflow orchestration; depends on `Prompter`, `GitClient`, `GitHubService`, `ProjectScaffolder`, `UvClient`, `ConfigSnapshot`, and `InitPreferences` via injection.
- `git_ops.py` — All `git` subprocess execution, `--porcelain=v1 -z -uall` parsing, index synchronization (`sync_staging`), upstream/commit state checks, safe pull/push, and structured log/detail/diff queries. Never calls `sys.exit()`.
- `project_init.py` — Multi-type project scaffolding (Python/`uv`, Zero-build Web, React+Vite, blank Git), valid Python package derivation/validation, and idempotent `pyproject.toml` configuration.
- `uv_ops.py` — `pyproject.toml` / `[project.scripts]` / `.venv` detection and `uv` command execution (`add`, `remove`, `sync`, `venv`, editable `tool install`).
- `commit_rules.py` — Canonical `COMMIT_TYPES` list (kept in sync with `cliff.toml`), scope normalization/validation (required lowercase), commit type matching, and Conventional Commit formatting.
- `config.py` — `python-dotenv` credential loading (`process env > ./.env > ~/.config/gitit/.env > legacy ~/.env`) without mutating `os.environ`, stdlib `tomllib` init preference loading (`~/.config/gitit/config.toml`), placeholder filtering, and template creation.
- `github_api.py` — Stdlib `urllib` GitHub REST client with injectable `opener` for tests, 401 anonymous fallback, and repo creation.
- `ui.py` — `Prompter` protocol and `QuestionaryUI` adapter isolating `questionary` / terminal details and centralized zh-Hant labels.

## Core Contracts & Invariants

1. **Zero-memorization UX**: Plain `gitit` must act as a context-aware interactive hub exposing all core capabilities (Commit, Push, Publish, Log with interactive filtering, Python/`uv` management when `pyproject.toml` exists, Config/Preferences, Clone, Multi-Type Init) without requiring users to remember subcommands or flags. Subcommands (`gitit init`, `gitit log`, `gitit config`) remain optional shortcuts.
2. **Commit format**: `<gitmoji> <type>(<scope>): <description>` with a required, lowercase conceptual scope. Initial commits suggest defaults (`🎉 init(init): initial commit`) without locking the type.
3. **Git & uv safety**: Never use shell string commands, force push, destructive reset, or automatic rebase. Refuse Publish on 0-commit repositories. Unchecking a previously staged file must unstage it (`git reset HEAD --` or `git rm --cached --` when no `HEAD`). Destructive/overwriting `uv` actions (`uv remove`, rebuilding an existing `.venv`, `uv tool install --force`) must require explicit user confirmation (`default=False`).
4. **Config**: Check `GITHUB_TOKEN` on demand (Clone / Publish only). Never print raw tokens in logs or `gitit config`. Keep personal `config.toml` out of project repositories.
5. **Tests at seams**: Keep tests in `tests/` targeting public module interfaces (`commit_rules`, `config`, `git_ops`, `github_api`, `project_init`, `uv_ops`, `workflows`, `cli`) using real `tmp_path` repos and fake UI/HTTP/runner adapters.

## Canonical Validation Commands

```bash
uv sync --locked --dev
uv run ruff check .
uv run ruff format --check .
uv run pytest -v
uv run python -m compileall -q src tests
```
