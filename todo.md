# 🐙 gitit - 待辦與演進清單

## ⏳ 規劃中 (Next / Backlog)

- [ ] 支援中／英文 CLI 語言切換（i18n）
- [ ] `gitit init` 強化：初始化專案時自動建立合法的 `src/<package>/` 結構與預設 `pyproject.toml`（`tool.uv`、`project.scripts`、`build-system`）
- [ ] 支援批次 pull 與 sync 多個本機專案
- [ ] 偵測專案並引導產生 CI/CD workflow 範本（`uv` / `requirements.txt`）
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
