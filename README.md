# 🐙 gitit (git-it)

> An interactive Git commit helper seamlessly integrating Conventional Commits and Gitmoji desu Wah! 🐙✨

## ✨ Core Features

- **Dual-Core Entry Navigation (Smart Detection)**:
    - **Inside a Git Repository**: Directly enters the workspace scanning and commit workflow.
    - **Outside a Git Repository**: Automatically prompts a two-choice guide to either "📥 Clone an existing project" or "✨ Create a brand new uv Python project".
- **🛠️ Smart Downgrade & Add-on Mechanism**:
    - When creating a new project, if `uv` is not installed on the system, it will automatically ask if you want to downgrade to a standard `git init` to create a clean folder.
    - If the project is successfully initialized with `uv`, it will thoughtfully ask if you want to bundle a virtual environment (`uv venv`) in one click.
- **🔍 Deep Penetration Detection (git status -s -u)**: Automatically penetrates newly created folders to fish out all untracked granular files for you to select, instead of just displaying cold, empty folder names!
- **🎨 Perfect Visual Alignment**: Extremely optimized for Windows and VS Code built-in terminal environments, dynamically correcting cursor rendering to guarantee perfect alignment with zero shaking.
- **💡 Safety Defense & Smart Push Guidance**:
    - All core commands are passed using list format to completely block Shell Injection vulnerabilities. It contains no forced overwrites or dangerous rebase commands; if a conflict occurs, it proactively alerts you and hands control back to the user.
    - **Scenario A (Clean Workspace)**: Runs background comparisons; if it detects missing commits, it immediately guides you to push and sync with one click.
    - **Scenario B (Changes in Workspace)**: Smoothly takes you through the perfect closed-loop workflow: Stage Files ➡️ Select Gitmoji ➡️ Local Commit ➡️ Ask to Push. If pushing is rejected due to new remote updates, it automatically alerts you and guides you safely through a `git pull` merge.
- **🗂️ Precise Status Mapping**: Translates abstract Git status codes (M , M, ??, MM) into elegant and easy-to-understand labels.

## 🔑 GitHub Token Authentication Guide

To allow the tool to smoothly fetch private repositories under your account, you need to set up your GitHub access credentials. Featuring "Smart Multi-Stage Environment Variable Detection", you can choose one of the following two locations based on your preference:

### 1. Get your GitHub Token

1. Log in to GitHub, click your avatar in the top right ➡️ **Settings**.
2. Find **Developer Settings** at the bottom of the left menu ➡️ **Personal Access Tokens** ➡️ **Tokens (classic)**.
3. Click **Generate new token (classic)**, check the **`repo`** scope, then generate and copy the token.

### 2. Configure the Environment Variable File (.env)

Please create a file named `.env` with the following format:

[CODE]

- Method A: Set and Forget [Global Configuration] (Most Recommended ⭐️)
    
    Drop the `.env` file directly into your computer's Home Directory:
    
    - Windows: `C:\Users\YourUsername\.env`
    - Mac / Linux: `~/.env`
        
        This way, no matter which empty folder you launch `gitit` from to download a project, the tool will automatically read your pass!
        
- Method B: Case-by-Case [Local Project Configuration]
    
    Place the `.env` file directly in the current project directory where your terminal is resting. If a `.env` file exists in that folder, the tool will prioritize it.
    

## ⚙️ Built-in Gitmoji / Commit Convention List

The tool follows a Gitmoji + Conventional Commits style with a required scope.

### Commit Message Format

```
<gitmoji> <type>(<scope>): <description>
```

Example:

```
✨ feat(sandbox): add optional popup scenario
🐛 fix(detector): prevent false-positive state detection
♻️ refactor(core): simplify observation polling
📝 docs(readme): document prototype execution
🎉 init(project): establish initial project baseline
```

### Scope Rules

- Scope is required.
- Use a short lowercase scope.
- Scope should identify the primary affected subsystem, feature, or area.
- Prefer stable conceptual scopes such as `sandbox`, `core`, `detector`, `cli`, `docs`, or `config`.
- Avoid using file names as scopes unless the file itself represents a meaningful project area.
- Keep the description concise and imperative.
- Prefer one task = one focused commit.

The tool has the following structured alignment conventions built-in, making your Git history look as clean as a work of art:

- **✨ feat(scope)**: Add new features / Inject new fields or modules
- **🐛 fix(scope)**: Fix bug / Troubleshoot and resolve code errors
- **🛡️ security(scope)**: Fortify the ultimate shield before submission / Security updates
- **📝 docs(scope)**: Modify README, comments, or documentation files
- **🐙 ci(scope)**: Local packaging, uv configuration, GitHub Actions integration
- **🎨 style(scope)**: Adjust code formatting, layout, notification bubble visuals (does not affect code logic)
- **🍱 assets(scope)**: Add static assets / Images, fonts, and multimedia files
- **🚀 deploy(scope)**: Prepare to release a new version / Compile EXE executable
- **⚡ perf(scope)**: Performance optimization / Improve automation script execution speed
- **♻️ refactor(scope)**: Code refactoring (neither a bug fix nor a new feature)
- **🔥 remove(scope)**: Delete unused old code, files, or features
- **➕ add_dep(scope)**: Add third-party package dependency (e.g., `uv add xxx`)
- **➖ rm_dep(scope)**: Remove third-party package dependency (e.g., `uv remove xxx`)
- **🔧 config(scope)**: Modify configuration files (e.g., `pyproject.toml`, `.gitignore`, or VS Code settings)
- **🎉 init(scope)**: Project initialization / Add brand new project structure or initial commit

## 🚀 Installation & Deployment Guide

This project is managed and globally installed using `uv`, the next-generation ultra-fast Python package manager.

### 1. Project Cloning & Environment Initialization

Please execute the following commands in order to download the project locally and complete the synchronization of the `uv` virtual environment and package dependencies:

[CODE]

### 2. Production Environment Installation (Global Use)

If you just want to use this handy tool directly in your global environment, please execute the following in the project root directory:

[CODE]

### 3. Developer Mode Installation (Editable Mode)

If you are currently refactoring the tool or tweaking the UI (e.g., modifying `main.py`) and want the changes to take effect globally for instant testing right after saving without re-installation, please execute:

[CODE]

> 💡 Windows Access Denied (os error 5) Troubleshooting Tip:
> 
> 
> If you encounter a "Scripts: Access Denied" error during re-installation, it means your current terminal or another VS Code window is holding onto `gitit.exe`. Simply close all terminals that have run the tool or restart VS Code to reinstall smoothly!
> 

## 🐙 Usage

No matter which Git project directory you are in, just gently tap this in your terminal (VS Code shortcut: `Ctrl + ``):

[CODE]

The tool will then automatically recognize the current environment: in a non-repository environment, it will guide you to clone a remote project or hatch a brand new uv + Git project with one click; in a repository environment, it provides a fully interactive guided workflow to help you efficiently and cleanly stage changes, write logs, and synchronize with the remote repository.

> feat: seamlessly stage, commit, and push to GitHub, "git" it done! 🚀
>