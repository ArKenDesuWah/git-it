"""Git and project scaffolding operations for gitit."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from gitit.commit_rules import matches_commit_type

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

        if index_status in ("R", "C") or worktree_status in ("R", "C"):
            if idx < total:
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
        result = subprocess.run(
            list(cmd),
            cwd=target_cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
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

    def reset_staging(self) -> None:
        """Unstage all currently staged changes safely without touching working files."""
        if self.has_commits():
            self._run(["git", "reset"])
        else:
            self._run(["git", "rm", "--cached", "-r", "."], check=False)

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

    def init_repository(self, target_dir: Path) -> None:
        target_dir.mkdir(parents=True, exist_ok=True)
        self._run(["git", "init"], cwd=target_dir)

    def init_uv_project(self, target_dir: Path, *, create_venv: bool = False) -> None:
        self._run(["uv", "init", str(target_dir)])
        if create_venv:
            self.create_uv_venv(target_dir)

    def create_uv_venv(self, target_dir: Path) -> None:
        self._run(["uv", "venv"], cwd=target_dir)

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
            for term in grep_terms:
                cmd.append(f"--grep={term}")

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
