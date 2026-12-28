"""Git and project scaffolding operations for gitit."""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gitit.commit_rules import matches_commit_type


def subprocess_no_window_kwargs() -> dict[str, Any]:
    """Return Windows `CREATE_NO_WINDOW` flag so GUI launches never flash console windows."""
    if sys.platform == "win32" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


_UNIT_SEP = "\x1f"
_RECORD_SEP = "\x1e"


class GitCommandError(RuntimeError):
    """Raised when a Git or scaffolding subprocess fails."""

    def __init__(
        self,
        message: str,
        *,
        cmd: Sequence[str] = (),
        returncode: int = 1,
        stdout: str = "",
        stderr: str = "",
    ) -> None:
        super().__init__(message)
        self.cmd = tuple(cmd)
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        self.message = message


@dataclass(frozen=True)
class ChangedFile:
    """Structured entry parsed from `git status --porcelain=v1 -z -uall`."""

    index_status: str
    worktree_status: str
    path: str
    orig_path: str | None = None

    @property
    def code(self) -> str:
        return f"{self.index_status}{self.worktree_status}"

    @property
    def is_staged(self) -> bool:
        return self.index_status not in (" ", "?")

    @property
    def is_unstaged(self) -> bool:
        return self.worktree_status != " "

    @property
    def is_untracked(self) -> bool:
        return self.code == "??"

    @property
    def display_path(self) -> str:
        if self.orig_path:
            return f"{self.orig_path} -> {self.path}"
        return self.path


@dataclass(frozen=True)
class PushResult:
    """Outcome of a `git push` operation."""

    ok: bool
    rejected_non_fast_forward: bool = False
    used_set_upstream: bool = False
    stdout: str = ""
    stderr: str = ""


@dataclass(frozen=True)
class PullResult:
    """Outcome of a safe `git pull` operation."""

    ok: bool
    stdout: str = ""
    stderr: str = ""


@dataclass(frozen=True)
class DiscardResult:
    """Outcome of discarding selected working-tree / index changes."""

    restored_paths: tuple[str, ...] = ()
    removed_paths: tuple[str, ...] = ()

    @property
    def total_count(self) -> int:
        return len(self.restored_paths) + len(self.removed_paths)


@dataclass(frozen=True)
class CommitEntry:
    """Summary entry parsed from `git log`."""

    full_hash: str
    short_hash: str
    author: str
    relative_date: str
    iso_date: str
    refs: str
    subject: str


@dataclass(frozen=True)
class CommitDetail:
    """Detailed metadata and stat summary for a single commit."""

    full_hash: str
    short_hash: str
    author: str
    iso_date: str
    refs: str
    body: str
    stat: str


@dataclass(frozen=True)
class RepoSummary:
    """Compact repository snapshot used by Portfolio badges and Workbench header."""

    is_repo: bool
    has_commits: bool = False
    branch: str = ""
    has_remote: bool = False
    upstream: str | None = None
    ahead: int = 0
    behind: int = 0
    changed_count: int = 0
    staged_count: int = 0


@dataclass(frozen=True)
class FileDiffPreview:
    """Unified diff or safe preview text for a working-tree file."""

    path: str
    content: str
    is_binary: bool = False
    is_truncated: bool = False
    is_untracked: bool = False


def parse_porcelain_z(raw: str) -> list[ChangedFile]:
    """Parse NUL-delimited output from `git status --porcelain=v1 -z -uall`."""
    if not raw:
        return []

    tokens = raw.split("\0")
    entries: list[ChangedFile] = []
    idx = 0
    total = len(tokens)

    while idx < total:
        token = tokens[idx]
        idx += 1
        if not token or len(token) < 4:
            continue

        index_status = token[0]
        worktree_status = token[1]
        path = token[3:]
        orig_path: str | None = None

        if (index_status in ("R", "C") or worktree_status in ("R", "C")) and idx < total:
            orig_path = tokens[idx]
            idx += 1

        entries.append(
            ChangedFile(
                index_status=index_status,
                worktree_status=worktree_status,
                path=path,
                orig_path=orig_path,
            )
        )

    return entries


class GitClient:
    """Encapsulates all Git and project scaffolding commands for a working directory."""

    def __init__(self, cwd: Path | None = None) -> None:
        self.cwd = cwd if cwd is not None else Path.cwd()

    def _run(
        self,
        cmd: Sequence[str],
        *,
        cwd: Path | None = None,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        target_cwd = cwd if cwd is not None else self.cwd
        try:
            result = subprocess.run(
                list(cmd),
                cwd=target_cwd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                **subprocess_no_window_kwargs(),
            )
        except FileNotFoundError as exc:
            raise GitCommandError(
                "系統找不到 `git` 指令，請先安裝 Git 並確認已加入 PATH。",
                cmd=cmd,
            ) from exc
        if check and result.returncode != 0:
            detail = (result.stderr or result.stdout or "未知錯誤").strip()
            raise GitCommandError(
                detail,
                cmd=cmd,
                returncode=result.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
            )
        return result

    def is_repository(self) -> bool:
        result = self._run(["git", "rev-parse", "--is-inside-work-tree"], check=False)
        return result.returncode == 0 and result.stdout.strip() == "true"

    def has_commits(self) -> bool:
        result = self._run(["git", "rev-parse", "--verify", "HEAD"], check=False)
        return result.returncode == 0

    def get_current_branch(self) -> str:
        result = self._run(["git", "branch", "--show-current"], check=False)
        return result.stdout.strip()

    def has_remote(self, name: str = "origin") -> bool:
        result = self._run(["git", "remote"], check=False)
        if result.returncode != 0:
            return False
        return name in result.stdout.split()

    def get_upstream_branch(self) -> str | None:
        result = self._run(
            ["git", "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"],
            check=False,
        )
        if result.returncode != 0:
            return None
        upstream = result.stdout.strip()
        return upstream or None

    def get_changed_files(self) -> list[ChangedFile]:
        result = self._run(["git", "status", "--porcelain=v1", "-z", "-uall"])
        return parse_porcelain_z(result.stdout)

    def sync_staging(
        self,
        all_files: Sequence[ChangedFile],
        selected_paths: Sequence[str],
    ) -> None:
        """Synchronize the Git index so it matches the user's selected files."""
        selected_set = set(selected_paths)
        has_head = self.has_commits()

        to_stage: list[str] = []
        to_unstage: list[str] = []

        for item in all_files:
            if item.path in selected_set:
                if item.is_unstaged or item.is_untracked or not item.is_staged:
                    to_stage.append(item.path)
            elif item.is_staged:
                to_unstage.append(item.path)
                if item.orig_path:
                    to_unstage.append(item.orig_path)

        if to_unstage:
            if has_head:
                self._run(["git", "reset", "HEAD", "--", *to_unstage])
            else:
                self._run(["git", "rm", "--cached", "--", *to_unstage])

        if to_stage:
            self._run(["git", "add", "--", *to_stage])

    def commit(self, message: str) -> str:
        result = self._run(["git", "commit", "-m", message])
        return result.stdout.strip()

    def get_unpushed_commits(self, limit: int = 20) -> list[str]:
        """Return commits that have not been pushed to the tracking upstream."""
        if not self.has_commits():
            return []

        upstream = self.get_upstream_branch()
        if upstream:
            result = self._run(["git", "log", f"{upstream}..HEAD", "--oneline"], check=False)
        elif self.has_remote("origin"):
            result = self._run(["git", "log", f"-n{limit}", "--oneline"], check=False)
        else:
            return []

        if result.returncode != 0:
            return []
        return [line.strip() for line in result.stdout.splitlines() if line.strip()]

    def push(self, *, branch: str | None = None, set_upstream: bool = False) -> PushResult:
        if set_upstream:
            target_branch = branch or self.get_current_branch()
            if not target_branch:
                return PushResult(
                    ok=False,
                    stderr="目前處於 detached HEAD 狀態，無法自動設定 upstream 分支。",
                )
            cmd = ["git", "push", "-u", "origin", target_branch]
        else:
            cmd = ["git", "push"]

        result = self._run(cmd, check=False)
        if result.returncode == 0:
            return PushResult(
                ok=True,
                used_set_upstream=set_upstream,
                stdout=result.stdout.strip(),
                stderr=result.stderr.strip(),
            )

        err_lower = result.stderr.lower()
        is_rejected = any(
            token in err_lower for token in ("rejected", "fetch first", "non-fast-forward")
        )
        return PushResult(
            ok=False,
            rejected_non_fast_forward=is_rejected,
            used_set_upstream=set_upstream,
            stdout=result.stdout.strip(),
            stderr=result.stderr.strip(),
        )

    def pull(self, branch: str) -> PullResult:
        """Perform a standard non-destructive `git pull origin <branch>`."""
        result = self._run(["git", "pull", "origin", branch], check=False)
        return PullResult(
            ok=result.returncode == 0,
            stdout=result.stdout.strip(),
            stderr=result.stderr.strip(),
        )

    def get_head_hash(self) -> str | None:
        """Return the current HEAD commit hash, or None on unborn/invalid repos."""
        result = self._run(["git", "rev-parse", "HEAD"], check=False)
        if result.returncode != 0:
            return None
        commit = result.stdout.strip()
        return commit or None

    def pull_ff_only(self, branch: str | None = None) -> PullResult:
        """Perform a safe fast-forward-only `git pull --ff-only` without rebasing or merging."""
        cmd = ["git", "pull", "--ff-only"]
        if branch and branch.strip():
            cmd.extend(["origin", branch.strip()])
        result = self._run(cmd, check=False)
        return PullResult(
            ok=result.returncode == 0,
            stdout=result.stdout.strip(),
            stderr=result.stderr.strip(),
        )

    def get_changed_files_between(self, old_ref: str, new_ref: str) -> tuple[str, ...]:
        """Return relative file paths changed between two Git refs."""
        result = self._run(
            ["git", "diff", "--name-only", f"{old_ref}..{new_ref}"],
            check=False,
        )
        if result.returncode != 0:
            return ()
        return tuple(line.strip() for line in result.stdout.splitlines() if line.strip())

    def add_remote_and_publish(self, clone_url: str, default_branch: str = "main") -> None:
        """Bind `origin` and push the initial branch; requires at least one local commit."""
        if not self.has_commits():
            raise GitCommandError("目前倉庫尚未有任何 Commit，無法直接發布至遠端。")

        self._run(["git", "remote", "add", "origin", clone_url])
        self._run(["git", "branch", "-M", default_branch])
        self._run(["git", "push", "-u", "origin", default_branch])

    def clone(self, clone_url: str, target_dir: Path) -> None:
        target_dir.mkdir(parents=True, exist_ok=True)
        self._run(["git", "clone", clone_url, "."], cwd=target_dir)

    def get_commit_log(
        self,
        *,
        limit: int = 20,
        all_branches: bool = False,
        commit_type: str | None = None,
        search: str | None = None,
    ) -> list[CommitEntry]:
        """Query structured commit history with optional branch, type, and keyword filters."""
        if limit <= 0:
            raise ValueError("limit 必須為大於 0 的整數。")
        if not self.has_commits():
            return []

        clean_type = commit_type.strip() if commit_type else ""
        clean_search = search.strip() if search else ""

        fmt = "%H%x1f%h%x1f%an%x1f%cr%x1f%cs%x1f%D%x1f%s%x1e"
        cmd: list[str] = ["git", "log", f"--format={fmt}"]
        if all_branches:
            cmd.append("--all")

        grep_terms: list[str] = []
        if clean_type:
            grep_terms.append(clean_type)
        if clean_search:
            grep_terms.append(clean_search)

        if grep_terms:
            cmd.extend(["--fixed-strings", "--regexp-ignore-case"])
            if len(grep_terms) > 1:
                cmd.append("--all-match")
            cmd.extend(f"--grep={term}" for term in grep_terms)

        if not clean_type:
            cmd.append(f"-n{limit}")

        result = self._run(cmd, check=False)
        if result.returncode != 0 or not result.stdout:
            return []

        entries: list[CommitEntry] = []
        for raw_record in result.stdout.split(_RECORD_SEP):
            record = raw_record.lstrip("\r\n")
            if not record:
                continue
            fields = record.split(_UNIT_SEP)
            if len(fields) != 7:
                continue
            entry = CommitEntry(
                full_hash=fields[0],
                short_hash=fields[1],
                author=fields[2],
                relative_date=fields[3],
                iso_date=fields[4],
                refs=fields[5].strip(),
                subject=fields[6],
            )
            if clean_type and not matches_commit_type(entry.subject, clean_type):
                continue
            entries.append(entry)
            if len(entries) >= limit:
                break

        return entries

    def get_commit_detail(self, commit_hash: str) -> CommitDetail:
        """Fetch full metadata, commit message body, and `--stat` summary for a commit."""
        meta_fmt = "%H%x1f%h%x1f%an%x1f%cs%x1f%D%x1f%B"
        meta_res = self._run(["git", "show", "--no-patch", f"--format={meta_fmt}", commit_hash])
        fields = meta_res.stdout.split(_UNIT_SEP, 5)
        if len(fields) != 6:
            raise GitCommandError(f"無法解析 Commit 資訊：{commit_hash}")

        stat_res = self._run(["git", "show", "--stat", "--format=", commit_hash])
        return CommitDetail(
            full_hash=fields[0].strip(),
            short_hash=fields[1].strip(),
            author=fields[2].strip(),
            iso_date=fields[3].strip(),
            refs=fields[4].strip(),
            body=fields[5].strip(),
            stat=stat_res.stdout.strip(),
        )

    def get_commit_diff(self, commit_hash: str) -> str:
        """Return the unified patch diff for a single commit."""
        res = self._run(["git", "show", "--format=", "--patch", commit_hash])
        return res.stdout.strip()

    def get_ahead_behind(self) -> tuple[int, int]:
        """Return `(ahead, behind)` commit counts relative to tracking upstream."""
        if not self.has_commits():
            return (0, 0)
        upstream = self.get_upstream_branch()
        if not upstream:
            return (0, 0)
        res = self._run(
            ["git", "rev-list", "--left-right", "--count", f"{upstream}...HEAD"],
            check=False,
        )
        if res.returncode != 0:
            return (0, 0)
        parts = res.stdout.strip().split()
        if len(parts) != 2:
            return (0, 0)
        try:
            behind = int(parts[0])
            ahead = int(parts[1])
        except ValueError:
            return (0, 0)
        return (ahead, behind)

    def get_repo_summary(self) -> RepoSummary:
        """Return a compact Git status snapshot for Portfolio cards and headers."""
        if not self.is_repository():
            return RepoSummary(is_repo=False)

        has_commits = self.has_commits()
        branch = self.get_current_branch()
        has_remote = self.has_remote("origin")
        upstream = self.get_upstream_branch() if has_commits else None
        ahead, behind = self.get_ahead_behind() if upstream else (0, 0)
        changed = self.get_changed_files()
        staged_count = sum(1 for item in changed if item.is_staged)
        return RepoSummary(
            is_repo=True,
            has_commits=has_commits,
            branch=branch,
            has_remote=has_remote,
            upstream=upstream,
            ahead=ahead,
            behind=behind,
            changed_count=len(changed),
            staged_count=staged_count,
        )

    def get_file_diff(
        self,
        changed: ChangedFile,
        *,
        max_bytes: int = 256_000,
    ) -> FileDiffPreview:
        """Return unified diff for a tracked file or safe diff-formatted preview for untracked."""
        if changed.is_untracked:
            return self._preview_untracked_file(changed.path, max_bytes=max_bytes)

        sections: list[str] = []
        if changed.is_staged:
            staged_res = self._run(["git", "diff", "--cached", "--", changed.path], check=False)
            if staged_res.stdout.strip():
                sections.append(staged_res.stdout.rstrip())
        if changed.is_unstaged:
            unstaged_res = self._run(["git", "diff", "--", changed.path], check=False)
            if unstaged_res.stdout.strip():
                sections.append(unstaged_res.stdout.rstrip())

        if len(sections) == 2:
            combined = (
                f"# --- Staged Changes ({changed.path}) ---\n"
                f"{sections[0]}\n\n"
                f"# --- Unstaged Changes ({changed.path}) ---\n"
                f"{sections[1]}"
            )
        elif sections:
            combined = sections[0]
        else:
            combined = ""

        is_binary = "Binary files " in combined and " differ" in combined
        if is_binary:
            return FileDiffPreview(
                path=changed.path,
                content=combined,
                is_binary=True,
                is_truncated=False,
                is_untracked=False,
            )

        encoded = combined.encode("utf-8", errors="replace")
        if len(encoded) > max_bytes:
            truncated = encoded[:max_bytes].decode("utf-8", errors="ignore")
            return FileDiffPreview(
                path=changed.path,
                content=truncated,
                is_binary=False,
                is_truncated=True,
                is_untracked=False,
            )

        return FileDiffPreview(
            path=changed.path,
            content=combined,
            is_binary=False,
            is_truncated=False,
            is_untracked=False,
        )

    def _preview_untracked_file(self, rel_path: str, *, max_bytes: int) -> FileDiffPreview:
        target = self.cwd / rel_path
        if not target.exists():
            return FileDiffPreview(
                path=rel_path,
                content="(檔案不存在)",
                is_untracked=True,
            )
        if target.is_dir():
            return FileDiffPreview(
                path=rel_path,
                content="(未追蹤目錄)",
                is_untracked=True,
            )
        try:
            with target.open("rb") as handle:
                raw = handle.read(max_bytes + 1)
        except OSError as exc:
            return FileDiffPreview(
                path=rel_path,
                content=f"(無法讀取檔案：{exc})",
                is_untracked=True,
            )

        is_truncated = len(raw) > max_bytes
        sample = raw[:max_bytes]
        if b"\x00" in sample:
            return FileDiffPreview(
                path=rel_path,
                content="Binary file (untracked) — preview omitted.",
                is_binary=True,
                is_truncated=False,
                is_untracked=True,
            )

        text = sample.decode("utf-8", errors="replace")
        lines = text.splitlines()
        header = [
            f"diff --git a/{rel_path} b/{rel_path}",
            "new file (untracked)",
            "--- /dev/null",
            f"+++ b/{rel_path}",
            f"@@ -0,0 +1,{len(lines)} @@",
        ]
        body = [f"+{line}" for line in lines]
        return FileDiffPreview(
            path=rel_path,
            content="\n".join([*header, *body]),
            is_binary=False,
            is_truncated=is_truncated,
            is_untracked=True,
        )

    def append_to_gitignore(self, pattern: str) -> tuple[Path, bool]:
        """Idempotently append a relative ignore pattern to `<repo>/.gitignore`."""
        clean = pattern.strip().replace("\\", "/")
        if not clean:
            raise ValueError("忽略規則不可為空白。")
        gitignore_path = self.cwd / ".gitignore"
        existing_lines: list[str] = []
        raw_text = ""
        if gitignore_path.is_file():
            raw_text = gitignore_path.read_text(encoding="utf-8", errors="replace")
            existing_lines = [line.strip() for line in raw_text.splitlines()]
        if clean in existing_lines:
            return gitignore_path, False

        prefix = "" if (not raw_text or raw_text.endswith(("\n", "\r"))) else "\n"
        gitignore_path.write_text(f"{raw_text}{prefix}{clean}\n", encoding="utf-8")
        return gitignore_path, True

    def _resolve_contained_path(self, rel_path: str) -> Path:
        raw = rel_path.strip() if isinstance(rel_path, str) else ""
        if not raw:
            raise ValueError("檔案路徑不可為空白。")
        normalized = raw.replace("\\", "/")
        candidate_rel = Path(normalized)
        if candidate_rel.is_absolute() or normalized.startswith("/"):
            raise ValueError(f"拒絕存取倉庫外的絕對路徑：{rel_path}")
        parts = [part for part in normalized.split("/") if part and part != "."]
        if not parts:
            raise ValueError(f"無效的檔案路徑：{rel_path}")
        if any(part == ".." for part in parts):
            raise ValueError(f"拒絕包含路徑穿越 (..) 的路徑：{rel_path}")
        if parts[0].lower() == ".git":
            raise ValueError(f"拒絕修改 Git 內部目錄：{rel_path}")

        root = self.cwd.resolve()
        target = self.cwd / Path(*parts)
        try:
            target.parent.resolve().relative_to(root)
        except ValueError as exc:
            raise ValueError(f"路徑超出倉庫範圍：{rel_path}") from exc
        if target.exists() and not target.is_symlink():
            resolved = target.resolve()
            if resolved == root:
                raise ValueError(f"拒絕刪除倉庫根目錄：{rel_path}")
            try:
                resolved.relative_to(root)
            except ValueError as exc:
                raise ValueError(f"路徑超出倉庫範圍：{rel_path}") from exc
        return target

    def _remove_working_tree_path(self, rel_path: str) -> bool:
        target = self._resolve_contained_path(rel_path)
        if target.is_symlink() or target.is_file():
            target.unlink(missing_ok=True)
            return True
        if target.is_dir():
            if target.resolve() == self.cwd.resolve():
                raise ValueError(f"拒絕刪除倉庫根目錄：{rel_path}")
            shutil.rmtree(target)
            return True
        return False

    def discard_changes(self, files: Sequence[ChangedFile]) -> DiscardResult:
        """Safely discard only the specified changed/untracked files without reset --hard."""
        if not files:
            return DiscardResult()

        deduped: list[ChangedFile] = []
        seen_items: set[tuple[str, str | None]] = set()
        for item in files:
            key = (item.path, item.orig_path)
            if key in seen_items:
                continue
            seen_items.add(key)
            self._resolve_contained_path(item.path)
            if item.orig_path:
                self._resolve_contained_path(item.orig_path)
            deduped.append(item)

        has_head = self.has_commits()
        untracked_remove: list[str] = []
        rm_cached: list[str] = []
        delete_worktree: list[str] = []
        restore_head_paths: list[str] = []

        for item in deduped:
            if item.is_untracked:
                untracked_remove.append(item.path)
                delete_worktree.append(item.path)
            elif not has_head:
                if item.is_staged:
                    rm_cached.append(item.path)
                delete_worktree.append(item.path)
            elif item.index_status in ("A", "C"):
                rm_cached.append(item.path)
                delete_worktree.append(item.path)
            elif item.index_status == "R" and item.orig_path:
                rm_cached.append(item.path)
                if item.path != item.orig_path:
                    delete_worktree.append(item.path)
                restore_head_paths.append(item.orig_path)
            else:
                restore_head_paths.append(item.path)

        rm_cached_unique = list(dict.fromkeys(rm_cached))
        restore_unique = list(dict.fromkeys(restore_head_paths))
        delete_unique = list(dict.fromkeys(delete_worktree))

        if rm_cached_unique:
            self._run(["git", "rm", "--cached", "--force", "--", *rm_cached_unique])

        if restore_unique:
            self._run(
                [
                    "git",
                    "restore",
                    "--source=HEAD",
                    "--staged",
                    "--worktree",
                    "--",
                    *restore_unique,
                ]
            )

        removed_paths = [
            rel_path
            for rel_path in delete_unique
            if self._remove_working_tree_path(rel_path) or rel_path in untracked_remove
        ]

        return DiscardResult(
            restored_paths=tuple(restore_unique),
            removed_paths=tuple(dict.fromkeys(removed_paths)),
        )
