# Master Dev Manager — Progress, Decisions & Discovery Handoff

> **Document Status**: Active Discovery & Design Handoff (Proposed direction clearly separated from implemented reality).  
> **Last Updated**: 2026-12-16  
> **Repository**: `gitit` (`master`, latest committed baseline: `37c181e`, 81 automated tests passing)

---

## 1. Current Implemented Baseline (Verified Reality)

`gitit` (`0.2.0`) is currently a modular, well-tested **single-command interactive CLI** (`uv` + `hatchling`, Python `>=3.11`).

### Implemented Modules (`src/gitit/`)
- `cli.py` (`gitit.cli:main`, `gitit.main:main` compatibility wrapper, `python -m gitit` via `__main__.py`):
  - Default no-arg `gitit` interactive hub + optional shortcuts (`--help`, `--version`, `gitit init`, `gitit log [-n|--all|--type|--search|--plain]`, `gitit config [--init]`).
- `workflows.py`:
  - Context-aware **looping interactive hub** inside and outside Git repos (`↩️ 返回主選單` across all submenus, auto-refreshing repo/uv state on return).
  - Interactive `Log` with detail view, on-demand full diff, and interactive filter menu (commit type, keyword, all branches, clear).
  - Multi-type Project Init wizard, GitHub Clone/Publish, Safe Pull on non-fast-forward rejection, `📦 Python / uv` menu with danger confirmations, and `⚙️ Config` management.
- `git_ops.py`:
  - Subprocess-safe `GitClient` (list args only, no `sys.exit()`), `--porcelain=v1 -z -uall` parsing (CJK/spaces/renames), exact index synchronization (`sync_staging` unstages unchecked files), upstream detection (`push -u origin <branch>`), 0-commit Publish guard, structured log/detail/diff queries.
- `project_init.py`:
  - 4 stack scaffolders: **Python (`uv`)**, **Zero-build Web** (`index.html`), **React + Vite** (JS/JSX default, optional TS), **Blank Git**.
  - Valid lowercase Python package name derivation/validation, idempotent `pyproject.toml` configuration (`[tool.uv]`, `[project.scripts]`, `hatchling`), removes root `main.py` in `src` layout while preserving it in `flat` layout.
- `uv_ops.py`:
  - `inspect_uv_project()` (`pyproject.toml`, `[project.scripts]`, `.venv`, deps/dev-deps) + `UvClient` (`add`, `remove`, `sync`, `venv`, editable `tool install`, read-only `tool list`).
- `commit_rules.py`:
  - 17 canonical Gitmoji + Conventional Commit types (aligned with `cliff.toml`), required lowercase scope normalization/validation, first-commit defaults (`🎉 init(init): initial commit`, unlocked type), subject type matching.
- `config.py`:
  - `python-dotenv` credential loading (`process env > ./.env > ~/.config/gitit/.env > legacy ~/.env` with migration hint) without mutating `os.environ`; placeholder filtering; token masking.
  - Stdlib `tomllib` init preference loading (`~/.config/gitit/config.toml`) + template writer.
- `github_api.py`:
  - Injectable-opener `urllib` client, 401 automatic downgrade to anonymous public mode, friendly 422/404 error reporting.
- `ui.py`:
  - `Prompter` protocol seam + `QuestionaryUI` adapter (`questionary`), clean zh-Hant copy (`[gitit]` + `🐙`).

### Engineering & Quality Status
- **Tests**: 81 passing (`uv run pytest -v`) across `test_commit_rules`, `test_config`, `test_git_ops`, `test_github_api`, `test_project_init`, `test_uv_ops`, `test_workflows`, `test_cli`.
- **Lint & CI**: `ruff check` + `ruff format --check` + `.github/workflows/ci.yml` (Ubuntu / macOS / Windows matrix).
- **Packaging**: `[tool.hatch.build]` configured in `pyproject.toml` so dev files (`.vscode/`, `todo.md`, `AGENTS.md`, `docs/`) are excluded from wheel/sdist.
- **Local Machine Note (Not in Git)**:
  - Personal `~/.config/gitit/config.toml` was created locally on the work PC (not tracked in Git). At home, run `gitit config --init` (or create `~/.config/gitit/config.toml`) to recreate your personal preferences.

---

## 2. Settled Product & Engineering Decisions

### Core CLI & Safety Contracts
1. **Zero-Memorization UX**: Users should never need to memorize commands or flags. Plain `gitit` exposes all capabilities interactively; subcommands remain optional shortcuts.
2. **Commit Format**: `<gitmoji> <type>(<scope>): <description>`, required lowercase scope, first commit pre-fills defaults without locking the type.
3. **Safety & Confirmations**: Never force push, auto-rebase, or destructively reset. Destructive/overwriting `uv` actions (`uv remove`, rebuilding existing `.venv`, `uv tool install --force`) always require explicit confirmation (`default=False`).
4. **Personal Init Preferences (`~/.config/gitit/config.toml`)**:
   - `python.version = "3.13"` (always default to latest supported version; downgrade only when a project does not support 3.13).
   - `python.layout = "src"` (`src/<package>/` removes root `main.py`; `flat` keeps `main.py`).
   - `python.extra_dirs = ["tests", "docs"]` (pre-checked; `scripts` stays available in checkbox).
   - `create_readme = true`, `create_venv = true`, `initial_commit = true`.
   - `web.extra_dirs = []`, `react.typescript = false`.
5. **Pre-Publish Security & History Gate**:
   - Audit confirmed `.env` was never tracked and zero real tokens exist in Git history.
   - Dev files currently in history: `.vscode/settings.json`, `todo.md`, `AGENTS.md`, `docs/design/`.
   - **Decision**: Defer final brand/package rename and public Git history cleanup until right before public PyPI publication.

### Master Dev Manager Vision — Round 1 Settled Decisions
The user has a personal knowledge manager (**Grimoire**) and wants this project to become their **Master Dev Manager** covering the full dev lifecycle (start-up, init, daily dev/toolchain, Git/GitHub, CI/CD, and publish) without remembering or guessing commands.

- **R1-Q1 (Interface Form Factor)**: **Desktop App + CLI** (dual surface sharing a single UI-agnostic Python core).
- **R1-Q2 (Management Scope)**: **Cross-Project Portfolio + Single-Project Detail** (scan configured project root folders + inspect/operate on individual projects).
- **R1-Q3 (v1 Capability Domains — 5 Pillars)**:
  1. **Start-up & Init**: Multi-type scaffolding (Python/`uv`, Zero-build Web, React+Vite, Blank Git), GitHub Clone, personal preferences.
  2. **Git & GitHub**: Staging sync, Gitmoji Commit, Push / Safe Pull, Publish, interactive Log & Diff, multi-repo batch sync.
  3. **Toolchain / Packages**: Full **Python (`uv`)** project + global `uv tool` management; extensible seam for **Node (`npm`/`pnpm`)**.
  4. **CI/CD & Quality / Release**: Stack-aware GitHub Actions CI generator/viewer, `git-cliff` Changelog, pre-publish checklist.
  5. **Workspace & Settings**: GitHub Token, project root directories, init preferences, quick open in VS Code / terminal / folder.
- **R1-Q4 (Evolution Strategy)**: **Evolve in-place** in this repository over the existing tested Python deep modules.

---

## 3. Open Questions — Round 2 (Resume at Home After Reading Home Files)

Feature coding is intentionally paused here so we can inspect the user's home files (e.g., **Grimoire** or related reference apps) and finalize Round 2 before producing the architecture blueprint + SVG UI mockup.

### Q1 — Desktop App Shell & Python Core Integration
- **Option A (Recommended)**: **`pywebview`** native OS WebView window (Edge WebView2 on Windows / WKWebView on macOS) + embedded local Python HTTP/JSON API + modern Web UI. Single `uv` Python project, lightweight, no Electron/Rust dual-toolchain overhead, closes cleanly with window.
- **Option B**: **Tauri (Rust)** or **Electron (Node)** shell calling a Python sidecar.
- **Option C**: Pure Python native GUI (**PySide6 / Qt**).

### Q2 — Desktop Frontend Stack (if WebView-based)
- **Option A (Recommended)**: **React + Vite (JavaScript/JSX)** aligned with `react-vite.md` (plain React state + clean CSS variables, no bloated state/routing/UI frameworks), built into static assets served to the desktop window.
- **Option B**: **Zero-build HTML / CSS / Vanilla JS** (no Node build step, simpler packaging, higher manual DOM state management cost as screens grow).

### Q3 — Workspace Portfolio Discovery & Registry
- **Option A (Recommended)**: Auto-scan configured project root directories (e.g., `C:\Users\<user>\projects`, configurable max depth default `2`, ignoring `.venv`/`node_modules`/`.git`) + manual pin/add paths, stored in `~/.config/gitit/config.toml`. Shows stack tags, branch, dirty count, ahead/behind, CI status, plus quick buttons (Open in VS Code / Terminal / Explorer).
- **Option B**: Manual project registration only (no root scanning).

### Q4 — Incremental Delivery Milestones (Vertical Slices)
- **Recommended 3-Milestone Plan**:
  - **Milestone 1 (Architecture Doc + SVG UI Mockup + Desktop MVP)**:
    - Write `docs/architecture/dev-manager.md` + SVG visual mockup for approval first.
    - Add `workspace.py` (portfolio scanning & status aggregation) + local API + desktop window entrypoint (`gitit app`).
    - MVP loop: Multi-project Portfolio sidebar/dashboard + Single-project Git Workbench (staging, Gitmoji commit, push/pull/publish, log+diff) + quick open VS Code/folder + settings.
  - **Milestone 2 (Init Wizard + Full `uv` Visual Manager)**:
    - Form-based multi-type Project Init wizard, GitHub Clone, project `uv` dependency manager + global `uv tool` list/upgrade/uninstall with danger confirmation modals.
  - **Milestone 3 (CI/CD Templates + Multi-Repo Batch Sync + Pre-Publish Gate)**:
    - Stack-aware GitHub Actions CI generator, `git-cliff` Changelog viewer, multi-repo safe sync, final brand rename & public Git history cleanup.

### Q5 — Visual Direction (for SVG Mockup & Grimoire Alignment)
- **Option A (Recommended)**: Modern dark-first developer aesthetic (Linear / Raycast / VS Code feel: deep charcoal surfaces, crisp 1px borders, clear semantic status indicators, monospace SHA/branch/diff, plus light theme toggle).
- **Option B**: Unified visual family matching **Grimoire** (check Grimoire files at home for exact palette, typography, layout language, and desktop stack!).
- **Option C**: Light-first minimalist workspace.

---

## 4. How to Resume at Home (Next Session Checklist)

1. **Read First**:
   - `AGENTS.md` (project contracts and validation commands)
   - `docs/design/dev-manager-discovery.md` (this file)
   - The user's home reference files (e.g., **Grimoire** project files to check its tech stack, desktop shell, visual design system, and any potential integration points).
2. **Confirm Round 2 (Q1–Q5)** informed by the home reference files.
3. **Before coding Milestone 1**: Produce the system architecture blueprint (`docs/architecture/dev-manager.md`) and **SVG visual draft(s)** for user review and approval.
4. **Remember user preferences**:
   - Always respond in Traditional Chinese (`zh-Hant`), keeping English technical keywords.
   - Ask multiple questions at once in plain text (only use interactive questionnaire tool when there is a single question).
   - Keep personal config (`~/.config/gitit/.env`, `~/.config/gitit/config.toml`) out of Git.
