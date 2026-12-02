import subprocess

import install
from install import _source_staleness


def _git(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True, capture_output=True, text=True,
    )


def _make_repo_with_remote(tmp_path, name="src"):
    remote = tmp_path / f"{name}.git"
    subprocess.run(
        ["git", "-c", "init.defaultBranch=main", "init", "--bare", "-q", str(remote)],
        check=True,
    )
    repo = tmp_path / name
    subprocess.run(
        ["git", "-c", "init.defaultBranch=main", "init", "-q", str(repo)],
        check=True,
    )
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    _git(repo, "remote", "add", "origin", str(remote))
    (repo / "f.txt").write_text("v1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    _git(repo, "push", "-q", "-u", "origin", "main")
    return repo, remote


def _commit(repo, filename, text):
    (repo / filename).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", f"add {filename}")


def _advance_origin(tmp_path, remote, commits, clone_name="advancer"):
    clone = tmp_path / clone_name
    subprocess.run(["git", "clone", "-q", str(remote), str(clone)], check=True)
    _git(clone, "config", "user.email", "t@t")
    _git(clone, "config", "user.name", "t")
    for index in range(commits):
        _commit(clone, f"c{index}.txt", f"c{index}\n")
    _git(clone, "push", "-q", "origin", "main")


def test_local_behind_origin_is_stale(tmp_path):
    repo, remote = _make_repo_with_remote(tmp_path)
    _advance_origin(tmp_path, remote, 2)
    _git(repo, "fetch", "-q", "origin", "main")

    result = _source_staleness(repo, fetch=False)

    assert result.is_stale is True
    assert result.behind == 2
    assert result.remote_ref == "origin/main"


def test_even_is_not_stale(tmp_path):
    repo, _ = _make_repo_with_remote(tmp_path)

    result = _source_staleness(repo, fetch=False)

    assert result.is_stale is False
    assert result.behind == 0
    assert result.remote_ref == "origin/main"


def test_ahead_only_is_not_stale(tmp_path):
    repo, _ = _make_repo_with_remote(tmp_path)
    _commit(repo, "local.txt", "local only\n")

    result = _source_staleness(repo, fetch=False)

    assert result.is_stale is False
    assert result.behind == 0


def test_never_fetched_origin_caught_only_when_fetching(tmp_path):
    repo, remote = _make_repo_with_remote(tmp_path)
    _advance_origin(tmp_path, remote, 2)
    _git(repo, "update-ref", "-d", "refs/remotes/origin/main")

    refs_only = _source_staleness(repo, fetch=False)
    assert refs_only.is_stale is False
    assert refs_only.remote_ref is None

    fetched = _source_staleness(repo, fetch=True)
    assert fetched.is_stale is True
    assert fetched.behind == 2
    assert fetched.fetched is True
    assert fetched.remote_ref == "origin/main"


def test_diverged_is_stale(tmp_path):
    repo, remote = _make_repo_with_remote(tmp_path)
    _commit(repo, "local.txt", "local only\n")
    _advance_origin(tmp_path, remote, 1)
    _git(repo, "fetch", "-q", "origin", "main")

    result = _source_staleness(repo, fetch=False)

    assert result.is_stale is True
    assert result.behind == 1


def test_no_remote_configured_is_not_stale(tmp_path):
    repo = tmp_path / "plain"
    subprocess.run(
        ["git", "-c", "init.defaultBranch=main", "init", "-q", str(repo)],
        check=True,
    )
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    _commit(repo, "f.txt", "v1\n")

    result = _source_staleness(repo, fetch=False)

    assert result.is_stale is False
    assert result.remote_ref is None
    assert result.reason is not None


def test_not_a_git_repo_is_not_stale(tmp_path):
    plain = tmp_path / "not_git"
    plain.mkdir()

    result = _source_staleness(plain, fetch=False)

    assert result.is_stale is False
    assert result.remote_ref is None
    assert result.reason is not None


def test_detached_head_without_default_branch_is_not_stale(tmp_path):
    repo, _ = _make_repo_with_remote(tmp_path)
    _git(repo, "checkout", "-q", "--detach", "HEAD")
    _git(repo, "branch", "-D", "main")

    result = _source_staleness(repo, fetch=False)

    assert result.is_stale is False
    assert result.reason is not None


def test_fetch_false_uses_cached_refs(tmp_path):
    repo, remote = _make_repo_with_remote(tmp_path)
    _advance_origin(tmp_path, remote, 1)

    result = _source_staleness(repo, fetch=False)

    assert result.is_stale is False
    assert result.behind == 0


def test_fetch_true_catches_unfetched_origin(tmp_path):
    repo, remote = _make_repo_with_remote(tmp_path)
    _advance_origin(tmp_path, remote, 2)

    result = _source_staleness(repo, fetch=True)

    assert result.is_stale is True
    assert result.behind == 2
    assert result.fetched is True


def test_fetch_timeout_falls_back_to_cached_refs(tmp_path, monkeypatch):
    repo, remote = _make_repo_with_remote(tmp_path)
    _advance_origin(tmp_path, remote, 2)
    monkeypatch.setattr(install, "_git_fetch", lambda *args, **kwargs: False)

    result = _source_staleness(repo, fetch=True)

    assert result.fetched is False
    assert result.is_stale is False
    assert result.behind == 0
    assert result.reason is not None
