# 🐙 gitit

> 整合 Conventional Commits 與 Gitmoji 的互動式 Git 命令列工具。

[![English](https://img.shields.io/badge/Language-English-gray?style=flat-square)](./README.md) [![繁體中文](https://img.shields.io/badge/語言-繁體中文-6C5CE7?style=flat-square)](./README.tw-HK.md)

## ✨ 核心特色

- **單一指令全互動總控台（免背指令）**：
  - 只需要記住一個指令：**`gitit`**。
  - **在 Git 倉庫內**：自動偵測目前狀態並將最相關動作設為預設第一項（暫存提交變更、推送未同步提交、一鍵 Publish 至 GitHub 或查看提交紀錄），同時常駐 **查看紀錄 (Log)** 與 **設定管理 (Config)** 入口。
  - **在非 Git 倉庫內**：提供「📥 複製現有 GitHub 專案」、「✨ 建立全新 `uv` Python 專案（無 `uv` 自動降級 `git init`，可選 `.venv`）」以及「⚙️ 設定與 Token 管理」。
- **精準暫存區同步與完整檔名支援**：
  - 採用 `git status --porcelain=v1 -z -uall`，正確解析子資料夾未追蹤檔案、空白與中文檔名，以及重新命名檔案（`old -> new`）。
  - 暫存區與勾選清單精準同步：取消勾選原本已暫存的檔案時，會自動執行 unstage，避免誤送非預期變更。
- **跨平台終端機互動體驗**：
  - 採用 `questionary`（基於 `prompt_toolkit`），在 Windows、macOS 與 Linux 終端機皆可穩定操作方向鍵與空白鍵勾選。
- **安全優先的 Git 操作**：
  - 所有子程序皆以參數列表傳遞（避免 Shell Injection），不含任何強制覆蓋或自動 rebase；禁止對尚未有任何 Commit 的空倉庫誤觸 Publish；未設定 upstream 的新分支會自動引導 `git push -u origin <branch>`；遠端落後遭拒時則引導安全執行標準 `git pull`。
- **免背參數的互動式歷史紀錄瀏覽**：
  - 直接從 `gitit` 主選單（或 `gitit log` 捷徑）檢視最近 Commit、展開完整訊息與 `--stat` 統計、按需展開完整 diff，並可透過選單互動篩選 Commit 類型、關鍵字與分支範圍。
- **按需檢查的 GitHub 設定**：
  - 日常本地 Commit 與 Push 完全不需設定 Token；僅在使用私有倉庫 Clone 或一鍵 Publish 等 GitHub API 功能時才會檢查並引導設定。

## 🔑 GitHub 設定指南（`.env`）

`gitit` 透過 `python-dotenv` 載入設定，優先順序由高至低為：

1. 目前 Shell 環境變數（`GITHUB_USERNAME`、`GITHUB_TOKEN`）
2. 目前工作目錄的專案 `.env`
3. 標準全域設定檔：
   - **Windows**：`C:\Users\<使用者名稱>\.config\gitit\.env`
   - **macOS / Linux**：`~/.config/gitit/.env`
4. 舊版相容路徑：`~/.env`（若未建立標準全域檔時只讀相容並提示遷移）

### 快速建立設定檔

執行以下指令即可自動建立全域設定檔範本：

```bash
gitit config --init
```

開啟 `~/.config/gitit/.env` 並填入您的 GitHub 資訊：

```env
GITHUB_USERNAME=您的GitHub帳號名稱
GITHUB_TOKEN=ghp_您產生的PersonalAccessToken
```

隨時檢視目前生效的設定狀態（Token 會自動遮罩顯示）：

```bash
gitit config
```

> **如何取得 GitHub Token**：登入 GitHub ➡️ 右上角頭像 **Settings** ➡️ 左側最下方 **Developer Settings** ➡️ **Personal Access Tokens** ➡️ **Tokens (classic)**，勾選 **`repo`** 權限後產生並複製金鑰。

## ⚙️ 內建 Gitmoji / 提交規範

`gitit` 採用 **Gitmoji + Conventional Commits** 格式，並強制要求填寫小寫 `scope`：

```text
<gitmoji> <type>(<scope>): <description>
```

範例：

```text
✨ feat(cli): add config subcommand
🐛 fix(git): unstage unchecked files before commit
♻️ refactor(core): split monolith into focused modules
📝 docs(readme): update configuration guide
🎉 init(init): initial commit
```

### Scope 規範

- **必填**，輸入時會自動去除前後空白並轉為小寫。
- 允許字元：小寫英數字與 `-`、`_`、`/`（需以英數字開頭）。
- 建議使用簡短且穩定的概念性子系統名稱，例如 `cli`、`core`、`config`、`git`、`ui`、`docs`。

### 支援的 Commit 類型

| 類型 | 說明 |
| --- | --- |
| **✨ feat** | 新增功能 / 注入新欄位或新模組 |
| **🐛 fix** | 修正 Bug / 排查解決程式錯誤 |
| **♻️ refactor** | 程式碼重構（非修 Bug 也非新增功能） |
| **📝 docs** | 修改 README、註解或說明文件 |
| **🎨 style** | 調整程式碼格式與排版（不影響邏輯） |
| **🍱 assets** | 新增靜態資產 / 圖片、字型、多媒體檔案 |
| **⚡ perf** | 效能優化 / 提升執行速度 |
| **🔧 config** | 修改設定檔（如 `pyproject.toml` / `cliff.toml`） |
| **⚙️ chore** | 日常維護 / `.gitignore` 與開發腳本 |
| **🐙 ci** | 打包、`uv` 設定、GitHub Actions CI/CD |
| **🚀 deploy** | 準備發布新版本 / 建置發行檔 |
| **🔥 remove** | 刪除不再使用的程式碼、檔案或功能 |
| **➕ add_dep** | 新增第三方套件依賴（例如 `uv add`） |
| **➖ rm_dep** | 移除第三方套件依賴（例如 `uv remove`） |
| **🛡️ security** | 安全性修補與防護強化 |
| **◀️ revert** | 版本回滾 / 撤銷先前的 Commit |
| **🎉 init** | 初始化專案 / 建立初始架構與 Commit |

## 🚀 安裝與部署指南

本專案使用 [`uv`](https://docs.astral.sh/uv/) 管理環境與全域工具安裝。

### 1. 下載專案並同步開發環境

```bash
git clone https://github.com/inastory/github-submit-tool.git
cd github-submit-tool
uv sync --dev
```

### 2. 全域安裝（日常使用）

```bash
uv tool install . --force
```

### 3. 開發者模式安裝（Editable Mode）

修改程式碼後免重新安裝、存檔即可直接測試全域 `gitit` 指令：

```bash
uv tool install --editable . --force
```

> 💡 **Windows 存取被拒（`os error 5`）排解**：重新安裝時若提示 `gitit.exe` 存取被拒，請關閉正在執行 `gitit` 的終端機視窗後再重試。

## 🐙 使用方式

在任意資料夾的終端機中，只需要記住一個指令：

```bash
gitit
```

`gitit` 會自動偵測環境並開啟情境主選單，將最可能需要執行的動作預選在第一項（Commit、Push、Publish、Log、Config、Clone 或建立專案）。

進階捷徑指令（選用，適合腳本或直接跳轉）：

```bash
gitit --help                       # 檢視使用說明與可用子命令
gitit --version                    # 顯示目前安裝版本
gitit log                          # 直接開啟互動式 Commit 歷史紀錄
gitit log -n 10 --type feat        # 依 Commit 類型篩選最近紀錄
gitit log --all --search cli       # 跨分支依關鍵字搜尋
gitit log --plain                  # 純文字輸出（方便複製或 pipe）
gitit config                       # 檢視設定來源與生效狀態
gitit config --init                # 建立 ~/.config/gitit/.env 設定檔範本
```

## 🧪 開發與驗證指令

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -v
```

## 📄 授權條款

[MIT](./LICENSE)
