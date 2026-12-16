# 🐙 gitit - 待辦與演進清單

## ⏳ 規劃中 (Next / Backlog)

- [ ] 支援中／英文 CLI 語言切換（i18n）
- [ ] 支援批次 pull 與 sync 多個本機專案
- [ ] 偵測專案並引導產生 CI/CD workflow 範本（`uv` / `requirements.txt`）

## 🔒 公開發布 PyPI 前必檢清單 (Pre-Publish Gate)

- [ ] 評估最終品牌與套件名稱（檢查 PyPI 撞名並決定是否由 `gitit` 更名）
- [ ] 清理公開 Git 歷史：確認無任何敏感資訊並排除開發輔助檔案（`.vscode/`、`todo.md`、`AGENTS.md`）
- [ ] 註冊 PyPI 帳號並配置 Trusted Publishing / 正式發布流程

## ✅ 已完成 (Done)

- [x] 重構專案結構，全面統一命名為 `gitit` 並導入 `hatchling`
- [x] 將單檔 `main.py` 重構為單一責任深模組（`cli`、`workflows`、`git_ops`、`commit_rules`、`config`、`github_api`、`ui`）
- [x] 建立獨立 UI Adapter 並由 `inquirer` 升級為跨平台 `questionary`
- [x] 修復檔名解析（`git status --porcelain=v1 -z -uall`）、暫存區精準同步（含單檔 unstage）、無 upstream 推送引導與 0 commit 空倉庫防呆
- [x] 統一 `~/.config/gitit/.env` 設定契約（改用 `python-dotenv`）並新增 `gitit config` 與 `--version` / `--help`
- [x] 建立 `pytest` 自動化測試、`ruff` 靜態檢查與跨平台 GitHub Actions CI（Windows / Ubuntu / macOS）
- [x] 修復並同步英文與繁體中文 README、補齊 `cliff.toml`、`LICENSE` 與 PyPI metadata
- [x] 實作互動式 Git Log 歷史紀錄瀏覽功能（`gitit log`，支援 `-n/--limit`、`--all`、`--type`、`--search`、`--plain` 與詳情／diff 檢視）
- [x] 升級為單一指令全互動總控台（免記子命令即可存取 Commit / Push / Publish / Log 互動篩選 / Config / Clone / Init）
- [x] 強化多類型專案初始化（Python `uv` 含合法 `src/<pkg>/` 與標準 `pyproject.toml`、Zero-build Web、React+Vite、空白 Git）與個人偏好檔 `~/.config/gitit/config.toml`
- [x] 整合 Python / `uv` 日常管理選單（`add` / `remove` / `sync` / `venv` / editable `tool install`，具破壞性操作一律先確認）與 `[tool.hatch.build]` 打包過濾
