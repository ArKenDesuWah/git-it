"""GitHub REST API client for gitit."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from gitit import __version__

USER_AGENT = f"gitit/{__version__}"
ACCEPT_HEADER = "application/vnd.github+json"
API_VERSION_HEADER = "2022-11-28"


@dataclass(frozen=True)
class GitHubRepo:
    """Minimal repository metadata needed by gitit."""

    name: str
    clone_url: str
    private: bool
    description: str = ""


@dataclass(frozen=True)
class FetchReposResult:
    """Outcome of listing GitHub repositories."""

    repos: list[GitHubRepo]
    used_token: bool
    token_invalid_downgraded: bool = False
    error: str | None = None


@dataclass(frozen=True)
class CreateRepoResult:
    """Outcome of creating a new GitHub repository."""

    ok: bool
    clone_url: str | None = None
    html_url: str | None = None
    error: str | None = None


def _extract_api_error(exc: urllib.error.HTTPError) -> str:
    try:
        raw = exc.read().decode("utf-8", errors="replace")
        data = json.loads(raw)
    except Exception:
        return exc.reason or f"HTTP {exc.code}"

    details: list[str] = []
    message = data.get("message")
    if isinstance(message, str) and message:
        details.append(message)

    errors = data.get("errors")
    if isinstance(errors, list):
        details.extend(
            str(err["message"]) for err in errors if isinstance(err, dict) and err.get("message")
        )

    return " — ".join(details) if details else (exc.reason or f"HTTP {exc.code}")


class GitHubClient:
    """Thin, testable GitHub REST API v3 client using stdlib urllib."""

    def __init__(
        self,
        *,
        opener: Callable[..., Any] = urllib.request.urlopen,
        timeout: float = 15.0,
    ) -> None:
        self._opener = opener
        self._timeout = timeout

    def _headers(self, token: str | None = None) -> dict[str, str]:
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": ACCEPT_HEADER,
            "X-GitHub-Api-Version": API_VERSION_HEADER,
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def fetch_repos(
        self,
        *,
        username: str | None,
        token: str | None,
    ) -> FetchReposResult:
        """Fetch repositories using token if present, downgrading cleanly on 401."""
        if token:
            url = "https://api.github.com/user/repos?per_page=100&sort=updated"
            req = urllib.request.Request(url, headers=self._headers(token))
            try:
                repos = self._read_repo_list(req)
                return FetchReposResult(repos=repos, used_token=True)
            except urllib.error.HTTPError as exc:
                if exc.code == 401:
                    if username:
                        fallback = self._fetch_public_repos(username)
                        return FetchReposResult(
                            repos=fallback.repos,
                            used_token=False,
                            token_invalid_downgraded=True,
                            error=fallback.error,
                        )
                    return FetchReposResult(
                        repos=[],
                        used_token=True,
                        error="GITHUB_TOKEN 認證失敗（HTTP 401），請重新產生並更新設定檔。",
                    )
                return FetchReposResult(
                    repos=[],
                    used_token=True,
                    error=f"GitHub API 回傳錯誤（HTTP {exc.code}）：{_extract_api_error(exc)}",
                )
            except Exception as exc:
                return FetchReposResult(
                    repos=[],
                    used_token=True,
                    error=f"無法連線至 GitHub API（請檢查網路連線）：{exc}",
                )

        if not username:
            return FetchReposResult(
                repos=[],
                used_token=False,
                error="未提供 GitHub 使用者帳號，無法讀取倉庫清單。",
            )
        return self._fetch_public_repos(username)

    def _fetch_public_repos(self, username: str) -> FetchReposResult:
        encoded_user = urllib.parse.quote(username.strip(), safe="")
        url = f"https://api.github.com/users/{encoded_user}/repos?per_page=100&sort=updated"
        req = urllib.request.Request(url, headers=self._headers(None))
        try:
            repos = self._read_repo_list(req)
            return FetchReposResult(repos=repos, used_token=False)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return FetchReposResult(
                    repos=[],
                    used_token=False,
                    error=f"找不到 GitHub 帳號 '{username}'，請檢查拼字是否正確。",
                )
            return FetchReposResult(
                repos=[],
                used_token=False,
                error=f"GitHub API 回傳錯誤（HTTP {exc.code}）：{_extract_api_error(exc)}",
            )
        except Exception as exc:
            return FetchReposResult(
                repos=[],
                used_token=False,
                error=f"無法連線至 GitHub API（請檢查網路連線）：{exc}",
            )

    def _read_repo_list(self, req: urllib.request.Request) -> list[GitHubRepo]:
        with self._opener(req, timeout=self._timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        return [
            GitHubRepo(
                name=str(item["name"]),
                clone_url=str(item["clone_url"]),
                private=bool(item.get("private", False)),
                description=str(item.get("description") or ""),
            )
            for item in payload
        ]

    def create_repo(
        self,
        name: str,
        *,
        token: str,
        private: bool = True,
        description: str = "Initialized by gitit",
    ) -> CreateRepoResult:
        """Create a repository under the authenticated GitHub user account."""
        url = "https://api.github.com/user/repos"
        body = json.dumps(
            {
                "name": name,
                "private": private,
                "description": description,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={**self._headers(token), "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with self._opener(req, timeout=self._timeout) as response:
                if response.status == 201:
                    data = json.loads(response.read().decode("utf-8"))
                    html_url = data.get("html_url")
                    return CreateRepoResult(
                        ok=True,
                        clone_url=str(data["clone_url"]),
                        html_url=str(html_url) if html_url else None,
                    )
                return CreateRepoResult(
                    ok=False,
                    error=f"建立倉庫未回傳預期狀態（HTTP {response.status}）。",
                )
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                return CreateRepoResult(
                    ok=False,
                    error="GITHUB_TOKEN 認證失敗（HTTP 401），請更新設定檔中的 Token。",
                )
            return CreateRepoResult(
                ok=False,
                error=f"建立 GitHub 倉庫失敗（HTTP {exc.code}）：{_extract_api_error(exc)}",
            )
        except Exception as exc:
            return CreateRepoResult(
                ok=False,
                error=f"無法連線至 GitHub API（請檢查網路連線）：{exc}",
            )
