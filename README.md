# 🐙 gitit

> Get it done — a **Master Dev Manager** combining a single-command interactive CLI (`gitit`) and a native **PySide6 Desktop Workbench** (`gitit app` / `gitit-app`) for multi-project Portfolio management, Git/GitHub workflows, Project Init, and Python (`uv`) management.

[![English](https://img.shields.io/badge/Language-English-6C5CE7?style=flat-square)](./README.md) [![繁體中文](https://img.shields.io/badge/語言-繁體中文-gray?style=flat-square)](./README.tw-HK.md)

## ✨ Core Features

- **Native PySide6 Desktop Workbench (`gitit app` / `gitit-app`, optional extra `gitit[app]`)**:
  - Multi-root **Portfolio Sidebar** with flexible folder scan modes (`categorized`, `flat`, `recursive`), custom user categories (create/rename/reorder), reorderable **Pinned** projects (drag-and-drop & right-click Up/Down/Top/Bottom), non-destructive Pin/Move/Hide overrides (`~/.config/gitit/workspace.json`), semantic status colors, one-click Quick Open (**VS Code / WT / CMD / PowerShell / Explorer**), and `+` menu (**Project Init Wizard**, **GitHub Clone**, **Add Root**).
  - 4-tab **Project Workbench** (including full Non-Git project support): **Changes** (staging sync, diff preview, `.gitignore` helper, Gitmoji commit, Pull/Push/Publish), **History** (filterable log & on-demand diff), **Files** (lazy tree explorer + read-only text/image preview + jump to VS Code/Explorer), and **Scripts & Env** (auto-detected `pyproject.toml` / `package.json` / `scripts/` runner with in-app `QProcess` live console + external terminal launch, plus visual Python/`uv` dependency & global `uv Tools` manager).
  - Built-in **Workbench Dark / Light** themes compiled from semantic `ThemeTokens`, plus a single-instance `QLocalServer` IPC seam (`focus`, `open_project`, `apply_theme`) and `--self-test`.
- **CLI Multi-Project Quick Open (`gitit open` & `gitit` Hub)**:
  - Shares the exact same `~/.config/gitit/workspace.json` index as `gitit-app` (Pinned → Recent → Category).
  - Fast zero-prompt launch for scripts or external orchestrators (e.g. `gitit open scribe --cmd`, `gitit open spotlight --folder`, `gitit open gitit --git`), or interactive selection with instant live Git summary on selection.
- **Zero-Memorization Interactive CLI Hub (`gitit`)**:
  - Remember just **one command**: `gitit`.
  - **Inside a Git repository**: Automatically detects repo status and highlights the most relevant next action by default (Commit changes, Push unpushed commits, Publish to GitHub, or Browse Commit Log), while keeping **Log**, **Config**, and (for Python projects) **📦 Python / `uv` management** directly in the menu.
  - **Outside a Git repository**: Offers **📥 Clone a GitHub repository**, **✨ Create a new project** (Python/`uv`, Zero-build Web, React+Vite, or blank Git), and **⚙️ Config & Preferences**.
- **Multi-Type Project Init & Personal Preferences (`~/.config/gitit/config.toml`)**:
  - Supports **Python (`uv`)** (explicit Python version defaulting to `3.13`, `src/<package>/` layout without a stray root `main.py` or flat layout, `hatchling` + `[tool.uv]` + optional CLI `[project.scripts]`, `.venv`), **Zero-build Web** (`index.html`), **React + Vite** (JS/JSX default, optional TS), and **Blank Git** repositories.
  - Select optional folders (`tests/`, `docs/`, `scripts/`, etc.) per project, with your personal defaults stored locally in `~/.config/gitit/config.toml` (never committed into project repos).
- **Integrated Python / `uv` Management**:
  - Automatically appears in the hub menu when `pyproject.toml` is present: `uv add`, `uv remove`, `uv sync --dev`, `uv venv`, and editable `uv tool install` (when `[project.scripts]` exists)—with explicit safety confirmation before destructive or overwriting actions.
- **Accurate Staging & Unicode Support**:
  - Parses `git status --porcelain=v1 -z -uall` to handle nested untracked files, spaces, Unicode/CJK filenames, and renames (`old -> new`) accurately.
  - Synchronizes the Git index with your checkbox selection—unchecking a previously staged file cleanly unstages it before committing.
- **Cross-Platform Interactive UI**:
  - Powered by `questionary` (`prompt_toolkit`) for smooth arrow/space navigation and clean rendering on Windows, macOS, and Linux terminals.
- **Safety-First Git Operations**:
  - Every subprocess uses argument lists (no shell injection), avoids forced overwrites or automatic rebases, blocks publishing empty 0-commit repositories, automatically sets upstream (`git push -u origin <branch>`) for untracked branches, and offers safe `git pull` guidance on non-fast-forward rejection.
- **Interactive Commit History & Filtering**:
  - Browse recent commits directly from the `gitit` menu (or `gitit log`), inspect full commit messages and `--stat` summaries, expand full diffs on demand, and filter interactively by commit type, keyword, or all branches—no CLI flags to memorize.
- **On-Demand GitHub Token Configuration**:
  - Local commit and push workflows work immediately without a token; `GITHUB_TOKEN` is checked only when using GitHub API features (private repo Clone or one-click Publish).

## 🔑 GitHub Configuration (`.env`)

`gitit` loads configuration using `python-dotenv` with the following precedence (highest first):

1. Shell environment variables (`GITHUB_USERNAME`, `GITHUB_TOKEN`)
2. Project-local `.env` (current working directory)
3. Canonical global config:
   - **Windows**: `C:\Users\<YourUsername>\.config\gitit\.env`
   - **macOS / Linux**: `~/.config/gitit/.env`
4. Legacy fallback: `~/.env` (read-only compatibility with a migration hint)

### Quick Setup

Create both the global credential template (`~/.config/gitit/.env`) and personal project-init preference file (`~/.config/gitit/config.toml`) with one command (or through `gitit` → `⚙️ Config`):

```bash
gitit config --init
```

Then open `~/.config/gitit/.env` and fill in your credentials:

```env
GITHUB_USERNAME=your_github_username
GITHUB_TOKEN=ghp_your_personal_access_token
```

To inspect your active configuration (tokens are masked automatically):

```bash
gitit config
```

> **How to get a GitHub Token**: Go to GitHub **Settings → Developer Settings → Personal Access Tokens → Tokens (classic)**, generate a token with the **`repo`** scope, and paste it into `~/.config/gitit/.env`.

## ⚙️ Built-in Gitmoji / Commit Convention

`gitit` enforces a clean Gitmoji + Conventional Commits format with a **required lowercase scope**:

```text
<gitmoji> <type>(<scope>): <description>
```

Examples:

```text
✨ feat(cli): add config subcommand
🐛 fix(git): unstage unchecked files before commit
♻️ refactor(core): split monolith into focused modules
📝 docs(readme): update configuration guide
🎉 init(init): initial commit
```

### Scope Rules

- Scope is **required** and automatically trimmed and lowercased.
- Allowed characters: lowercase letters, digits, `-`, `_`, `/` (starting with an alphanumeric character).
- Prefer short conceptual subsystem scopes such as `cli`, `core`, `config`, `git`, `ui`, or `docs`.

### Supported Commit Types

| Type | Description |
| --- | --- |
| **✨ feat** | Add new features or modules |
| **🐛 fix** | Fix bugs or resolve runtime errors |
| **♻️ refactor** | Refactor code without changing external behavior |
| **📝 docs** | Update README, comments, or documentation |
| **🎨 style** | Adjust formatting or styling (no logic changes) |
| **🍱 assets** | Add static assets (images, fonts, media) |
| **⚡ perf** | Performance optimizations |
| **🔧 config** | Update configuration files (`pyproject.toml`, `cliff.toml`, etc.) |
| **⚙️ chore** | Routine maintenance (`.gitignore`, local dev scripts) |
| **🐙 ci** | Packaging, `uv` configuration, GitHub Actions CI/CD |
| **🚀 deploy** | Prepare releases or build distributables |
| **🔥 remove** | Remove unused code, files, or features |
| **➕ add_dep** | Add third-party dependencies |
| **➖ rm_dep** | Remove third-party dependencies |
| **🛡️ security** | Security fixes and hardening |
| **◀️ revert** | Revert previous commits |
| **🎉 init** | Project initialization / initial commit |

## 🚀 Installation

Requires **Python >= 3.13** and [`uv`](https://docs.astral.sh/uv/).

### 1. Clone and Sync Dependencies

```bash
git clone https://github.com/ArKenDesuWah/git-it.git
cd git-it
uv sync --dev
```

### 2. Launch the Desktop App (`gitit[app]`)

```bash
uv run gitit app
# Side-effect-free runtime check:
uv run gitit app --self-test
```

### 3. Install Globally (`uv tool`)

```bash
# CLI only (lightweight):
uv tool install . --force
# CLI + PySide6 Desktop App (`gitit app` & `gitit-app`):
uv tool install ".[app]" --force
```

### 4. Editable Install (for Local Development)

```bash
uv tool install --editable . --force
```

> 💡 **Windows `os error 5` (Access Denied) tip**: If reinstalling fails because `gitit.exe` is in use, close terminals currently running `gitit` and retry.

## 🐙 Usage

You only need to remember **one command** in any directory:

```bash
gitit
```

`gitit` opens a context-aware interactive menu with the most likely action pre-selected (Commit, Push, Publish, Log, Config, Clone, or Create Project).

Optional CLI shortcuts (for scripting or power users):

```bash
gitit --help                       # Show usage and available commands
gitit --version                    # Show installed gitit version
gitit init                         # Jump straight to multi-type project creation
gitit log                          # Jump straight to interactive commit history
gitit log -n 10 --type feat        # Filter recent commits by type
gitit log --all --search cli       # Search across all branches
gitit log --plain                  # Non-interactive plain-text log
gitit config                       # Inspect active credentials & init preferences
gitit config --init                # Create ~/.config/gitit/.env & config.toml templates
```

## 🧪 Development & Verification

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -v
```

## 📄 License

[MIT](./LICENSE)
