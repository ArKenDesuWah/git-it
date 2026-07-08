# 🐙 gitit - 開源準備待辦清單

## ⏳ 待辦事項 (To-do)
- [ ] 實作查看 Git Log 歷史紀錄功能 (`gitit log`)
- [ ] 重構代碼(單一責任)
- [ ] 新增英文版
- [ ] 撰寫精美的英文與中文 README.md
- [ ] 註冊 PyPI 帳號並配置發布 Token
- [ ] 測試在 Linux 與 Mac 環境下的相容性
- [ ] feat: add src folder and package folder when init (ensure the package folder name is legitimate)
- [ ] feat: default setting for pyproject.toml (tool.uv, project.scripts,and build-system)
- [ ] feat: pull and sync for all project
- [ ] feat: detect and ask for create CI/CD template(uv/requirement.txt).

## ✅ 已完成 (Done)
- [x] 重構專案結構，全面統一命名為 `gitit`
- [x] 引入 `hatchling` 作為現代化打包建構後端
- [x] 修復全新 Git 倉庫（無 HEAD）時的鎖定 Bug