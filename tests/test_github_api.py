import io
import json
import urllib.error
import urllib.request

from gitit.github_api import GitHubClient


class _FakeResponse:
    def __init__(self, status: int, payload: object):
        self.status = status
        self._data = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_fetch_repos_with_valid_token_returns_private_and_public():
    captured_urls: list[str] = []
    captured_auth: list[str | None] = []

    def fake_opener(req: urllib.request.Request, timeout: float = 15.0):
        captured_urls.append(req.full_url)
        captured_auth.append(req.get_header("Authorization"))
        return _FakeResponse(
            200,
            [
                {
                    "name": "secret-app",
                    "clone_url": "https://github.com/u/secret-app.git",
                    "private": True,
                    "description": "Private tool",
                },
                {
                    "name": "public-lib",
                    "clone_url": "https://github.com/u/public-lib.git",
                    "private": False,
                    "description": None,
                },
            ],
        )

    client = GitHubClient(opener=fake_opener)
    result = client.fetch_repos(username="u", token="ghp_valid")

    assert result.error is None
    assert result.used_token is True
    assert result.token_invalid_downgraded is False
    assert len(result.repos) == 2
    assert result.repos[0].private is True
    assert result.repos[1].description == ""
    assert "api.github.com/user/repos" in captured_urls[0]
    assert captured_auth[0] == "Bearer ghp_valid"


def test_fetch_repos_downgrades_to_anonymous_on_401():
    calls = 0

    def fake_opener(req: urllib.request.Request, timeout: float = 15.0):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise urllib.error.HTTPError(
                req.full_url, 401, "Unauthorized", {}, io.BytesIO(b'{"message":"Bad credentials"}')
            )
        assert req.get_header("Authorization") is None
        assert "api.github.com/users/alice/repos" in req.full_url
        return _FakeResponse(
            200,
            [
                {
                    "name": "demo",
                    "clone_url": "https://github.com/alice/demo.git",
                    "private": False,
                    "description": "Public demo",
                }
            ],
        )

    client = GitHubClient(opener=fake_opener)
    result = client.fetch_repos(username="alice", token="expired_token")

    assert calls == 2
    assert result.error is None
    assert result.used_token is False
    assert result.token_invalid_downgraded is True
    assert [r.name for r in result.repos] == ["demo"]


def test_fetch_repos_handles_404_user_not_found():
    def fake_opener(req: urllib.request.Request, timeout: float = 15.0):
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b"{}"))

    client = GitHubClient(opener=fake_opener)
    result = client.fetch_repos(username="ghost-user", token=None)

    assert result.repos == []
    assert result.error is not None
    assert "ghost-user" in result.error


def test_create_repo_returns_clone_url_on_201():
    def fake_opener(req: urllib.request.Request, timeout: float = 15.0):
        assert req.get_method() == "POST"
        assert req.get_header("X-github-api-version") == "2022-11-28"
        body = json.loads(req.data.decode("utf-8"))
        assert body["name"] == "new-proj"
        assert body["private"] is True
        return _FakeResponse(
            201,
            {
                "clone_url": "https://github.com/alice/new-proj.git",
                "html_url": "https://github.com/alice/new-proj",
            },
        )

    client = GitHubClient(opener=fake_opener)
    result = client.create_repo("new-proj", token="ghp_ok", private=True)

    assert result.ok is True
    assert result.clone_url == "https://github.com/alice/new-proj.git"
    assert result.html_url == "https://github.com/alice/new-proj"
    assert result.error is None


def test_create_repo_reports_422_duplicate_cleanly():
    def fake_opener(req: urllib.request.Request, timeout: float = 15.0):
        payload = json.dumps(
            {
                "message": "Repository creation failed.",
                "errors": [{"message": "name already exists on this account"}],
            }
        ).encode("utf-8")
        raise urllib.error.HTTPError(
            req.full_url, 422, "Unprocessable Entity", {}, io.BytesIO(payload)
        )

    client = GitHubClient(opener=fake_opener)
    result = client.create_repo("dup-proj", token="ghp_ok", private=True)

    assert result.ok is False
    assert result.error is not None
    assert "name already exists" in result.error
