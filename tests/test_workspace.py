"""Tests for flexible portfolio discovery, stack detection, and workspace.json persistence."""

from __future__ import annotations

import json
from pathlib import Path

from gitit.git_ops import RepoSummary
from gitit.workspace import (
    AppearanceConfig,
    CategoryDef,
    CustomScriptDef,
    ProjectOverride,
    RootScanMode,
    TerminalProfile,
    ToolsConfig,
    WorkspaceConfig,
    WorkspaceRoot,
    apply_config_to_projects,
    assign_project_to_folder,
    assign_projects_to_folder,
    create_project_folder,
    delete_project_folder,
    detect_stack_tags,
    discover_workspace,
    find_matching_projects,
    get_project_custom_icon,
    get_project_custom_scripts,
    get_project_display_name,
    get_project_folder,
    get_project_launch_pref,
    get_project_script_labels,
    get_project_script_order,
    get_project_script_prefer_terminal,
    list_effective_categories,
    load_status_cache,
    load_status_cache_snapshot,
    load_workspace_config,
    make_folder_pin_token,
    normalize_project_key,
    record_recent_project,
    rename_project_folder,
    reorder_folder_projects,
    reorder_pinned_projects,
    save_status_cache,
    save_workspace_config,
    set_folder_pinned,
    set_items_pinned,
    set_project_custom_icon,
    set_project_custom_scripts,
    set_project_display_name,
    set_project_launch_pref,
    set_project_pinned,
    set_project_script_label,
    set_project_script_order,
    set_project_script_prefer_terminal,
    set_projects_category,
    set_projects_hidden,
    suggest_folder_name,
)


def _mk_git(path: Path) -> None:
    (path / ".git").mkdir(parents=True, exist_ok=True)


def test_discover_categorized_ignores_dot_underscore_and_portable_tools(tmp_path: Path) -> None:
    # Real categorized projects
    gitit_dir = tmp_path / "tool-devops" / "gitit"
    _mk_git(gitit_dir)
    (gitit_dir / "pyproject.toml").write_text("[tool.uv]\npackage = true\n", encoding="utf-8")

    spotlight_dir = tmp_path / "life-hololive" / "spotlight"
    _mk_git(spotlight_dir)
    (spotlight_dir / "manifest.json").write_text('{"manifest_version": 3}', encoding="utf-8")
    (spotlight_dir / "package.json").write_text(
        '{"dependencies": {"react": "^19"}, "devDependencies": {"vite": "^6"}}',
        encoding="utf-8",
    )

    # Portable tool without any project marker -> must be ignored
    portable = tmp_path / "tool-media" / "ffmpeg"
    portable.mkdir(parents=True)
    (portable / "ffmpeg.exe").write_bytes(b"MZ")

    # Dot and underscore folders -> must be ignored by default
    archived = tmp_path / ".archived" / "old-repo"
    _mk_git(archived)
    knowledge = tmp_path / "_shared" / "notes"
    _mk_git(knowledge)

    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(tmp_path), mode=RootScanMode.CATEGORIZED),)
    )
    res = discover_workspace(cfg)

    assert not res.warnings
    by_name = {p.name: p for p in res.projects}
    assert set(by_name) == {"gitit", "spotlight"}
    assert by_name["gitit"].category == "tool-devops"
    assert by_name["gitit"].stack_tags == ("Python/uv",)
    assert by_name["spotlight"].category == "life-hololive"
    assert by_name["spotlight"].stack_tags == ("Chrome Ext", "React/Vite")


def test_discover_flat_and_recursive_stop_at_project_marker(tmp_path: Path) -> None:
    flat_root = tmp_path / "flat_ws"
    app_a = flat_root / "alpha"
    _mk_git(app_a)
    (app_a / "index.html").write_text("<h1>hi</h1>", encoding="utf-8")

    rec_root = tmp_path / "rec_ws"
    outer = rec_root / "team" / "mono"
    _mk_git(outer)
    nested = outer / "subpkg"
    (nested / "pyproject.toml").parent.mkdir(parents=True)
    (nested / "pyproject.toml").write_text("[project]\nname='sub'\n", encoding="utf-8")

    deep = rec_root / "group" / "sub" / "rust-cli"
    deep.mkdir(parents=True)
    (deep / "Cargo.toml").write_text("[package]\nname='r'\n", encoding="utf-8")

    cfg = WorkspaceConfig(
        roots=(
            WorkspaceRoot(
                id="flat",
                path=str(flat_root),
                mode=RootScanMode.FLAT,
                default_category="FlatApps",
            ),
            WorkspaceRoot(
                id="rec",
                path=str(rec_root),
                mode=RootScanMode.RECURSIVE,
                max_depth=4,
            ),
        )
    )
    res = discover_workspace(cfg)
    by_name = {p.name: p for p in res.projects}
    assert set(by_name) == {"alpha", "mono", "rust-cli"}
    assert by_name["alpha"].category == "FlatApps"
    assert by_name["alpha"].stack_tags == ("Web",)
    assert by_name["mono"].category == "team"
    assert by_name["rust-cli"].stack_tags == ("Rust",)
    # Subpackage inside `mono` was NOT double-counted
    assert "subpkg" not in by_name


def test_user_category_override_pin_hide_and_manual_project(tmp_path: Path) -> None:
    root = tmp_path / "root"
    p1 = root / "cat-a" / "proj-one"
    p2 = root / "cat-a" / "proj-two"
    external = tmp_path / "outside" / "manual-proj"
    _mk_git(p1)
    _mk_git(p2)
    _mk_git(external)

    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(root), mode=RootScanMode.CATEGORIZED),),
        categories=(
            CategoryDef(id="Favorites", label="Favorites", order=0),
            CategoryDef(id="cat-a", label="cat-a", order=1),
        ),
        manual_projects=(str(external),),
        project_overrides={
            normalize_project_key(p1): ProjectOverride(category="Favorites", pinned=True),
            normalize_project_key(p2): ProjectOverride(hidden=True),
        },
    )

    res = discover_workspace(cfg)
    names = [p.name for p in res.projects]
    assert names == ["proj-one", "manual-proj"]
    assert res.projects[0].pinned is True
    assert res.projects[0].category == "Favorites"
    assert res.projects[0].detected_category == "cat-a"
    # Disk folder was never moved
    assert p1.is_dir()

    cats = list_effective_categories(cfg, res.projects)
    assert [c.label for c in cats[:2]] == ["Favorites", "cat-a"]

    # include_hidden reveals p2
    all_res = discover_workspace(cfg, include_hidden=True)
    assert {p.name for p in all_res.projects} == {"proj-one", "proj-two", "manual-proj"}


def test_workspace_config_roundtrip_and_corrupt_fallback(tmp_path: Path) -> None:
    cfg_path = tmp_path / "workspace.json"
    original = WorkspaceConfig(
        roots=(
            WorkspaceRoot(
                id="r1",
                path=str(tmp_path),
                mode=RootScanMode.RECURSIVE,
                max_depth=3,
                default_category="Custom",
            ),
        ),
        categories=(CategoryDef(id="Custom", label="Custom", order=0),),
        manual_projects=(str(tmp_path / "manual"),),
        project_overrides={
            normalize_project_key(tmp_path / "demo"): ProjectOverride(
                category="Custom", pinned=True, hidden=False
            )
        },
        tools=ToolsConfig(editor_command=("code", "{path}")),
        appearance=AppearanceConfig(
            active_theme_id="workbench-light",
            external_theme_pack_path=None,
            refresh_on_focus=False,
        ),
    )

    save_workspace_config(original, cfg_path)
    loaded, warn = load_workspace_config(cfg_path)
    assert warn is None
    assert loaded == original

    # Corrupt JSON degrades gracefully
    cfg_path.write_text("{not valid json", encoding="utf-8")
    fallback, warn2 = load_workspace_config(cfg_path)
    assert warn2 is not None
    assert fallback == WorkspaceConfig()


def test_detect_stack_tags_handles_invalid_json_gracefully(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text("{broken", encoding="utf-8")
    (tmp_path / "manifest.json").write_text(json.dumps({"not_mv": True}), encoding="utf-8")
    assert detect_stack_tags(tmp_path) == ("Node",)


def test_recent_mru_ordering_and_find_matching_projects(tmp_path: Path) -> None:
    root = tmp_path / "projects"
    p_alpha = root / "cat-a" / "alpha"
    p_beta = root / "cat-b" / "beta"
    p_gitit = root / "cat-b" / "gitit"
    p_gitit_demo = root / "cat-b" / "gitit-demo"
    for p in (p_alpha, p_beta, p_gitit, p_gitit_demo):
        _mk_git(p)

    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(root), mode=RootScanMode.CATEGORIZED),),
        project_overrides={normalize_project_key(p_beta): ProjectOverride(pinned=True)},
    )
    cfg = record_recent_project(cfg, p_gitit_demo)
    cfg = record_recent_project(cfg, p_gitit)
    cfg = record_recent_project(cfg, p_gitit_demo, max_items=2)  # deduplicate & promote

    assert len(cfg.ui_state.recent_projects) == 2
    res = discover_workspace(cfg)
    # Pinned (beta) first -> Recent MRU (gitit-demo, gitit) -> remaining (alpha)
    assert [p.name for p in res.projects] == ["beta", "gitit-demo", "gitit", "alpha"]

    # Exact name match wins over substring (`gitit` matches only `gitit`, not `gitit-demo`)
    exact = find_matching_projects(res.projects, "gitit")
    assert [p.name for p in exact] == ["gitit"]

    # Substring match returns both
    partial = find_matching_projects(res.projects, "git")
    assert {p.name for p in partial} == {"gitit", "gitit-demo"}


def test_workspace_config_backward_compat_without_recent_or_default_terminal(
    tmp_path: Path,
) -> None:
    cfg_path = tmp_path / "workspace.json"
    cfg_path.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "roots": [{"id": "r1", "path": str(tmp_path), "mode": "flat"}],
                "tools": {"editorCommand": ["code", "{path}"]},
                "uiState": {"lastSelectedProject": None, "collapsedCategories": []},
            }
        ),
        encoding="utf-8",
    )
    loaded, warn = load_workspace_config(cfg_path)
    assert warn is None
    assert loaded.tools.default_terminal == TerminalProfile.WT
    assert loaded.tools.cmd_command == ("cmd.exe", "/k")
    assert loaded.ui_state.recent_projects == ()
    assert loaded.ui_state.pinned_order == ()


def test_pinned_order_persistence_and_reordering(tmp_path: Path) -> None:
    root = tmp_path / "projects"
    p_a = root / "cat" / "alpha"
    p_b = root / "cat" / "beta"
    p_c = root / "cat" / "gamma"
    p_hidden = root / "cat" / "delta-hidden"
    for p in (p_a, p_b, p_c, p_hidden):
        _mk_git(p)

    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(root), mode=RootScanMode.CATEGORIZED),),
        project_overrides={
            normalize_project_key(p_hidden): ProjectOverride(pinned=True, hidden=True),
        },
    )
    cfg = set_project_pinned(cfg, normalize_project_key(p_c), True)
    cfg = set_project_pinned(cfg, normalize_project_key(p_a), True)
    cfg = set_project_pinned(cfg, normalize_project_key(p_b), True)

    # Pin order matches insertion order: gamma, alpha, beta
    res = discover_workspace(cfg)
    assert [p.name for p in res.projects] == ["gamma", "alpha", "beta"]

    # Custom reorder via visible pinned list preserves hidden pinned entry at tail
    cfg = reorder_pinned_projects(
        cfg,
        [normalize_project_key(p_b), normalize_project_key(p_c), normalize_project_key(p_a)],
    )
    assert cfg.ui_state.pinned_order == (
        normalize_project_key(p_b),
        normalize_project_key(p_c),
        normalize_project_key(p_a),
        normalize_project_key(p_hidden),
    )

    # Roundtrip through workspace.json preserves pinnedOrder
    cfg_path = tmp_path / "workspace.json"
    save_workspace_config(cfg, cfg_path)
    loaded, warn = load_workspace_config(cfg_path)
    assert warn is None
    assert loaded.ui_state.pinned_order == cfg.ui_state.pinned_order
    assert [p.name for p in discover_workspace(loaded).projects] == ["beta", "gamma", "alpha"]

    # In-place apply_config_to_projects unpins beta cleanly
    unpinned_cfg = set_project_pinned(loaded, normalize_project_key(p_b), False)
    updated = apply_config_to_projects(res.projects, unpinned_cfg)
    assert [p.name for p in updated if p.pinned] == ["gamma", "alpha"]
    assert normalize_project_key(p_b) not in unpinned_cfg.ui_state.pinned_order


def test_status_cache_roundtrip_and_corrupt_fallback(tmp_path: Path) -> None:
    cache_path = tmp_path / "status_cache.json"
    key_a = normalize_project_key(tmp_path / "alpha")
    key_b = normalize_project_key(tmp_path / "beta")
    summaries = {
        key_a: RepoSummary(
            is_repo=True,
            has_commits=True,
            branch="main",
            has_remote=True,
            upstream="origin/main",
            ahead=2,
            behind=1,
            changed_count=3,
            staged_count=1,
        ),
        key_b: RepoSummary(is_repo=False),
    }

    save_status_cache(summaries, cache_path, last_synced_at="2026-12-20T20:00:00+08:00")
    loaded = load_status_cache(cache_path)
    assert loaded == summaries
    snap = load_status_cache_snapshot(cache_path)
    assert snap.summaries == summaries
    assert snap.last_synced_at == "2026-12-20T20:00:00+08:00"

    # Corrupt cache degrades silently to empty dict
    cache_path.write_text("{corrupt", encoding="utf-8")
    assert load_status_cache(cache_path) == {}


def test_project_custom_scripts_roundtrip_in_workspace_json(tmp_path: Path) -> None:
    proj = tmp_path / "scribe"
    key = normalize_project_key(proj)
    scripts = (
        CustomScriptDef(
            name="dev",
            command=("uv", "run", "scribe", "--dev"),
            prefer_terminal=True,
        ),
    )
    cfg = set_project_custom_scripts(WorkspaceConfig(), key, scripts)
    cfg = set_project_script_order(cfg, key, ["project.scripts:scribe", "custom:dev"])
    assert get_project_custom_scripts(cfg, key) == scripts
    assert get_project_script_order(cfg, key) == ("project.scripts:scribe", "custom:dev")

    cfg_path = tmp_path / "workspace.json"
    save_workspace_config(cfg, cfg_path)
    reloaded, warn = load_workspace_config(cfg_path)
    assert warn is None
    assert get_project_custom_scripts(reloaded, key) == scripts
    assert get_project_script_order(reloaded, key) == ("project.scripts:scribe", "custom:dev")


def test_custom_icon_override_and_legacy_theme_migration(tmp_path: Path) -> None:
    proj = tmp_path / "demo-app"
    key = normalize_project_key(proj)
    icon_file = tmp_path / "custom.svg"

    cfg = set_project_custom_icon(WorkspaceConfig(), key, str(icon_file))
    assert get_project_custom_icon(cfg, key) == str(icon_file)

    cfg_path = tmp_path / "workspace.json"
    save_workspace_config(cfg, cfg_path)
    loaded, warn = load_workspace_config(cfg_path)
    assert warn is None
    assert get_project_custom_icon(loaded, key) == str(icon_file)

    cleared = set_project_custom_icon(loaded, key, None)
    assert get_project_custom_icon(cleared, key) is None

    # Legacy M1/M2 workspace.json without themeGeneration migrates workbench-dark -> twilight-forge
    legacy_path = tmp_path / "legacy_workspace.json"
    legacy_path.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "appearance": {"activeThemeId": "workbench-dark"},
            }
        ),
        encoding="utf-8",
    )
    migrated, warn2 = load_workspace_config(legacy_path)
    assert warn2 is None
    assert migrated.appearance.active_theme_id == "twilight-forge"

    # Explicit workbench-light in legacy file is preserved
    legacy_light = tmp_path / "legacy_light.json"
    legacy_light.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "appearance": {"activeThemeId": "workbench-light"},
            }
        ),
        encoding="utf-8",
    )
    migrated_light, warn3 = load_workspace_config(legacy_light)
    assert warn3 is None
    assert migrated_light.appearance.active_theme_id == "workbench-light"


def test_virtual_project_folders_roundtrip_pin_order_and_single_membership(
    tmp_path: Path,
) -> None:
    p0 = tmp_path / "suite" / "aurora-ep0"
    p1 = tmp_path / "suite" / "aurora-ep1"
    p2 = tmp_path / "tools" / "nebula-cli"
    k0, k1, k2 = (normalize_project_key(p) for p in (p0, p1, p2))

    assert suggest_folder_name(["aurora-ep0", "aurora-ep1"]) == "aurora"
    assert suggest_folder_name(["alpha", "beta"]) == "alpha Group"

    cfg = WorkspaceConfig()
    cfg = set_project_pinned(cfg, k2, True)
    cfg = set_project_pinned(cfg, k0, True)

    cfg, folder = create_project_folder(cfg, "Aurora", [k0, k1], category="Suite")
    assert folder.id == "aurora"
    assert folder.pinned is True  # auto-pinned because k0 was pinned
    folder_token = make_folder_pin_token("aurora")
    assert cfg.ui_state.pinned_order == (k2, folder_token, k0)
    assert get_project_folder(cfg, k0) == folder
    assert get_project_folder(cfg, k1) == folder
    assert get_project_folder(cfg, k2) is None

    # Moving k1 into a second folder enforces single-folder membership
    cfg, folder2 = create_project_folder(cfg, "Other Suite", [k1])
    assert get_project_folder(cfg, k1) == folder2
    assert get_project_folder(cfg, k0).id == "aurora"
    assert next(f for f in cfg.folders if f.id == "aurora").project_keys == (k0,)

    # Move k1 back into aurora, reorder members, rename, and interleave pinned order
    cfg = assign_project_to_folder(cfg, k1, "aurora")
    cfg = reorder_folder_projects(cfg, "aurora", [k1, k0])
    cfg = rename_project_folder(cfg, "aurora", "Aurora Series")
    cfg = reorder_pinned_projects(cfg, [folder_token, k2])
    assert cfg.ui_state.pinned_order[:2] == (folder_token, k2)

    cfg_path = tmp_path / "workspace.json"
    save_workspace_config(cfg, cfg_path)
    loaded, warn = load_workspace_config(cfg_path)
    assert warn is None
    aurora = next(f for f in loaded.folders if f.id == "aurora")
    assert aurora.name == "Aurora Series"
    assert aurora.project_keys == (k1, k0)
    assert aurora.category == "Suite"
    assert aurora.pinned is True
    assert loaded.ui_state.pinned_order[:2] == (folder_token, k2)

    # Unpin and delete folder preserves member keys intact without stale pin token
    unpinned = set_folder_pinned(loaded, "aurora", False)
    assert next(f for f in unpinned.folders if f.id == "aurora").pinned is False
    assert folder_token not in unpinned.ui_state.pinned_order

    deleted = delete_project_folder(loaded, "aurora")
    assert all(f.id != "aurora" for f in deleted.folders)
    assert folder_token not in deleted.ui_state.pinned_order


def test_batch_workspace_helpers_pin_folder_category_and_hide(tmp_path: Path) -> None:
    p0 = tmp_path / "suite" / "aurora-ep0"
    p1 = tmp_path / "suite" / "aurora-ep1"
    p2 = tmp_path / "tools" / "nebula-cli"
    k0, k1, k2 = (normalize_project_key(p) for p in (p0, p1, p2))

    cfg = WorkspaceConfig()
    cfg, folder = create_project_folder(cfg, "Aurora", [k0])
    f_token = make_folder_pin_token(folder.id)

    # Batch pin mixed folder token + standalone project keys
    cfg = set_items_pinned(cfg, [f_token, k1, k2], True)
    assert next(f for f in cfg.folders if f.id == folder.id).pinned is True
    assert cfg.project_overrides[k1].pinned is True
    assert cfg.project_overrides[k2].pinned is True
    assert set(cfg.ui_state.pinned_order) >= {f_token, k1, k2}

    # Batch move multiple projects into an existing folder
    cfg = assign_projects_to_folder(cfg, [k1, k2], folder.id)
    assert next(f for f in cfg.folders if f.id == folder.id).project_keys == (k0, k1, k2)

    # Batch category change adds new category if missing
    cfg = set_projects_category(cfg, [k1, k2], "BatchCat")
    assert cfg.project_overrides[k1].category == "BatchCat"
    assert cfg.project_overrides[k2].category == "BatchCat"
    assert any(c.label == "BatchCat" for c in cfg.categories)

    # Batch hide & unpin mixed tokens
    cfg = set_projects_hidden(cfg, [k2], True)
    assert cfg.project_overrides[k2].hidden is True
    cfg = set_items_pinned(cfg, [f_token, k1], False)
    assert next(f for f in cfg.folders if f.id == folder.id).pinned is False
    assert cfg.project_overrides[k1].pinned is False
    assert f_token not in cfg.ui_state.pinned_order
    assert k1 not in cfg.ui_state.pinned_order


def test_project_launch_pref_roundtrip_and_default(tmp_path: Path) -> None:
    proj = tmp_path / "suite" / "demo-app"
    key = normalize_project_key(proj)

    cfg = WorkspaceConfig()
    assert get_project_launch_pref(cfg, key) == (None, False)

    cfg = set_project_launch_pref(
        cfg,
        key,
        script_id="project.scripts:demo-app",
        in_terminal=True,
    )
    assert get_project_launch_pref(cfg, key) == ("project.scripts:demo-app", True)

    cfg_path = tmp_path / "workspace.json"
    save_workspace_config(cfg, cfg_path)
    loaded, warn = load_workspace_config(cfg_path)
    assert warn is None
    assert get_project_launch_pref(loaded, key) == ("project.scripts:demo-app", True)

    # Switching back to inline omits lastLaunchInTerminal from JSON
    cfg_inline = set_project_launch_pref(
        loaded,
        key,
        script_id="uv shortcut:test",
        in_terminal=False,
    )
    save_workspace_config(cfg_inline, cfg_path)
    raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert raw["projectOverrides"][key]["lastLaunchScriptId"] == "uv shortcut:test"
    assert "lastLaunchInTerminal" not in raw["projectOverrides"][key]
    loaded2, warn2 = load_workspace_config(cfg_path)
    assert warn2 is None
    assert get_project_launch_pref(loaded2, key) == ("uv shortcut:test", False)


def test_project_display_name_and_script_labels_roundtrip(tmp_path: Path) -> None:
    root_dir = tmp_path / "projects"
    proj_dir = root_dir / "demo-ep0"
    proj_dir.mkdir(parents=True)
    (proj_dir / ".git").mkdir()
    key = normalize_project_key(proj_dir)

    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(root_dir), mode=RootScanMode.FLAT, max_depth=1),)
    )
    assert get_project_display_name(cfg, key) is None
    assert get_project_script_labels(cfg, key) == {}

    cfg = set_project_display_name(cfg, key, "  Demo Episode Zero  ")
    cfg = set_project_script_label(cfg, key, "scripts/:scripts/push.ps1", "Push Release")
    cfg = set_project_script_label(cfg, key, "uv shortcut:test", "Run Tests")
    assert get_project_display_name(cfg, key) == "Demo Episode Zero"
    assert get_project_script_labels(cfg, key) == {
        "scripts/:scripts/push.ps1": "Push Release",
        "uv shortcut:test": "Run Tests",
    }

    cfg_path = tmp_path / "workspace.json"
    save_workspace_config(cfg, cfg_path)
    raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert raw["projectOverrides"][key]["displayName"] == "Demo Episode Zero"
    assert raw["projectOverrides"][key]["scriptLabels"] == {
        "scripts/:scripts/push.ps1": "Push Release",
        "uv shortcut:test": "Run Tests",
    }

    loaded, warn = load_workspace_config(cfg_path)
    assert warn is None
    scan = discover_workspace(loaded)
    assert len(scan.projects) == 1
    assert scan.projects[0].name == "Demo Episode Zero"
    assert scan.projects[0].path == proj_dir

    # Clearing restores folder name and omits empty keys from workspace.json
    cleared = set_project_display_name(loaded, key, "   ")
    cleared = set_project_script_label(cleared, key, "scripts/:scripts/push.ps1", None)
    cleared = set_project_script_label(cleared, key, "uv shortcut:test", "")
    reapplied = apply_config_to_projects(scan.projects, cleared)
    assert reapplied[0].name == "demo-ep0"
    save_workspace_config(cleared, cfg_path)
    raw_cleared = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert "displayName" not in raw_cleared["projectOverrides"][key]
    assert "scriptLabels" not in raw_cleared["projectOverrides"][key]

    # script_prefer_terminal highlight override roundtrips and clears cleanly
    pref_cfg = set_project_script_prefer_terminal(cleared, key, "scripts/:scripts/push.ps1", True)
    save_workspace_config(pref_cfg, cfg_path)
    loaded_pref, warn_pref = load_workspace_config(cfg_path)
    assert warn_pref is None
    assert get_project_script_prefer_terminal(loaded_pref, key) == {
        "scripts/:scripts/push.ps1": True
    }
    cleared_pref = set_project_script_prefer_terminal(
        loaded_pref,
        key,
        "scripts/:scripts/push.ps1",
        None,
    )
    save_workspace_config(cleared_pref, cfg_path)
    raw_pref_cleared = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert "scriptPreferTerminal" not in raw_pref_cleared["projectOverrides"][key]
