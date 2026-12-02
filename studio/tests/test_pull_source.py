import argparse
import shutil
import subprocess

import install
from install import _fast_forward_source, _source_auto_pull_enabled


def _git(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True, capture_output=True, text=True,
    )


def _head(repo):
    result = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True, text=True, check=True,
    )
    return result.stdout.strip()


def _make_source(tmp_path, name="src"):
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
    (repo / "studio").mkdir()
    (repo / "studio" / "run_phase.py").write_text("# studio\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    _git(repo, "push", "-q", "-u", "origin", "main")
    return repo, remote


def _advance_origin(tmp_path, remote):
    clone = tmp_path / "advancer"
    subprocess.run(["git", "clone", "-q", str(remote), str(clone)], check=True)
    _git(clone, "config", "user.email", "t@t")
    _git(clone, "config", "user.name", "t")
    (clone / "advance.txt").write_text("advance\n", encoding="utf-8")
    _git(clone, "add", "-A")
    _git(clone, "commit", "-qm", "advance")
    _git(clone, "push", "-q", "origin", "main")
    return _head(clone)


def _behind_source(tmp_path, name="src"):
    repo, remote = _make_source(tmp_path, name=name)
    _advance_origin(tmp_path, remote)
    staleness = install._source_staleness(repo, fetch=True)
    assert staleness.is_stale
    return repo, remote, staleness


def _write_update_toml(repo, body):
    studio = repo / ".studio"
    studio.mkdir(exist_ok=True)
    (studio / "update.toml").write_text(body, encoding="utf-8")


def test_auto_pull_enabled_true_when_opted_in(tmp_path):
    repo, _ = _make_source(tmp_path)
    _write_update_toml(repo, "[update]\nauto_pull_source = true\n")
    assert _source_auto_pull_enabled(repo) is True


def test_auto_pull_false_when_flag_off(tmp_path):
    repo, _ = _make_source(tmp_path)
    _write_update_toml(repo, "[update]\nauto_pull_source = false\n")
    assert _source_auto_pull_enabled(repo) is False


def test_auto_pull_false_when_file_missing(tmp_path):
    repo, _ = _make_source(tmp_path)
    assert _source_auto_pull_enabled(repo) is False


def test_auto_pull_false_when_update_table_missing(tmp_path):
    repo, _ = _make_source(tmp_path)
    _write_update_toml(repo, "[other]\nauto_pull_source = true\n")
    assert _source_auto_pull_enabled(repo) is False


def test_auto_pull_false_when_key_missing(tmp_path):
    repo, _ = _make_source(tmp_path)
    _write_update_toml(repo, "[update]\nsomething_else = true\n")
    assert _source_auto_pull_enabled(repo) is False


def test_auto_pull_false_on_malformed_toml(tmp_path):
    repo, _ = _make_source(tmp_path)
    _write_update_toml(repo, "[update]\nauto_pull_source = = broken\n")
    assert _source_auto_pull_enabled(repo) is False


def test_auto_pull_false_on_non_git_dir(tmp_path):
    plain = tmp_path / "not_a_repo"
    plain.mkdir()
    _write_update_toml(plain, "[update]\nauto_pull_source = true\n")
    assert _source_auto_pull_enabled(plain) is False


def test_ff_pulls_clean_behind_source(tmp_path):
    repo, remote, staleness = _behind_source(tmp_path)
    origin_head = _head(tmp_path / "advancer")

    result = _fast_forward_source(repo, staleness)

    assert result.pulled is True
    assert result.reason is None
    assert result.new_head is not None
    assert _head(repo) == origin_head
    merge_count = subprocess.run(
        ["git", "-C", str(repo), "rev-list", "--count", "--merges", "main"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert merge_count == "0"


def test_ff_skips_dirty_tree(tmp_path):
    repo, _, staleness = _behind_source(tmp_path)
    before = _head(repo)
    (repo / "studio" / "run_phase.py").write_text("# dirty\n", encoding="utf-8")

    result = _fast_forward_source(repo, staleness)

    assert result.pulled is False
    assert result.new_head is None
    assert "uncommitted" in result.reason
    assert _head(repo) == before


def test_ff_skips_on_feature_branch(tmp_path):
    repo, _, staleness = _behind_source(tmp_path)
    before = _head(repo)
    _git(repo, "checkout", "-q", "-b", "feat")

    result = _fast_forward_source(repo, staleness)

    assert result.pulled is False
    assert result.new_head is None
    assert "feat" in result.reason
    assert _head(repo) == before


def test_ff_skips_when_diverged(tmp_path):
    repo, _, staleness = _behind_source(tmp_path)
    (repo / "local_work.txt").write_text("local\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "local work")
    before = _head(repo)

    result = _fast_forward_source(repo, staleness)

    assert result.pulled is False
    assert result.new_head is None
    assert "diverged" in result.reason or "fast-forward" in result.reason
    assert _head(repo) == before


STUDIO_ROOT = install._get_studio_root()


def _installable_source_behind(tmp_path, monkeypatch):
    root = tmp_path / "src"
    source = root / "studio"
    shutil.copytree(
        STUDIO_ROOT, source,
        ignore=shutil.ignore_patterns(
            "__pycache__", "*.pyc", ".pytest_cache", "output", "knowledge",
        ),
    )
    remote = tmp_path / "origin.git"
    subprocess.run(
        ["git", "-c", "init.defaultBranch=main", "init", "--bare", "-q", str(remote)],
        check=True,
    )
    subprocess.run(
        ["git", "-c", "init.defaultBranch=main", "init", "-q", str(root)],
        check=True,
    )
    _git(root, "config", "user.email", "t@t")
    _git(root, "config", "user.name", "t")
    _git(root, "remote", "add", "origin", str(remote))
    (root / ".gitignore").write_text(
        ".studio/\nstudio/output/\nstudio/knowledge/\n__pycache__/\n", encoding="utf-8"
    )
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "init")
    _git(root, "push", "-q", "-u", "origin", "main")

    consumer = tmp_path / "consumer"
    consumer.mkdir()
    install.install_studio(consumer, source)

    marker = "# pull-source integration marker\n"
    clone = tmp_path / "advancer"
    subprocess.run(["git", "clone", "-q", str(remote), str(clone)], check=True)
    _git(clone, "config", "user.email", "t@t")
    _git(clone, "config", "user.name", "t")
    run_phase_py = clone / "studio" / "run_phase.py"
    run_phase_py.write_text(
        run_phase_py.read_text(encoding="utf-8") + marker, encoding="utf-8"
    )
    _git(clone, "add", "-A")
    _git(clone, "commit", "-qm", "advance")
    _git(clone, "push", "-q", "origin", "main")

    monkeypatch.setattr(install, "_get_studio_root", lambda: source)
    return source, consumer, marker


def _update_args(target):
    return argparse.Namespace(
        target=target, force=False, no_fetch=False, no_hook=True, pull_source=False
    )


def test_update_auto_pull_fast_forwards_source(tmp_path, monkeypatch):
    source, consumer, marker = _installable_source_behind(tmp_path, monkeypatch)
    _write_update_toml(source.parent, "[update]\nauto_pull_source = true\n")
    origin_head = _head(tmp_path / "advancer")

    result = install.update_studio(consumer)

    assert result["source_pull"]["pulled"] is True
    assert result["staleness"] is None
    assert result["source_note"] is None
    assert _head(source) == origin_head
    snapshot = (consumer / ".studio" / "source" / "run_phase.py").read_text(encoding="utf-8")
    assert marker in snapshot


def test_update_opted_in_but_dirty_falls_back(tmp_path, monkeypatch):
    source, consumer, _ = _installable_source_behind(tmp_path, monkeypatch)
    _write_update_toml(source.parent, "[update]\nauto_pull_source = true\n")
    tracked = source / "run_phase.py"
    tracked.write_text(tracked.read_text(encoding="utf-8") + "# local edit\n", encoding="utf-8")

    result = install.update_studio(consumer)

    assert result["source_pull"]["pulled"] is False
    assert result["source_pull"]["reason"]
    assert result["staleness"]["is_stale"] is True


def test_update_not_opted_in_unchanged(tmp_path, monkeypatch):
    source, consumer, _ = _installable_source_behind(tmp_path, monkeypatch)

    result = install.update_studio(consumer)

    assert result["source_pull"] is None
    assert result["staleness"]["is_stale"] is True
    assert result["source_note"]


def test_update_pull_source_flag_overrides_absent_config(tmp_path, monkeypatch):
    source, consumer, _ = _installable_source_behind(tmp_path, monkeypatch)
    origin_head = _head(tmp_path / "advancer")

    result = install.update_studio(consumer, pull_source=True)

    assert result["source_pull"]["pulled"] is True
    assert result["staleness"] is None
    assert _head(source) == origin_head


def test_do_update_prints_fast_forwarded(tmp_path, monkeypatch, capsys):
    import run_phase

    source, consumer, _ = _installable_source_behind(tmp_path, monkeypatch)
    _write_update_toml(source.parent, "[update]\nauto_pull_source = true\n")

    run_phase._do_update(_update_args(consumer))

    out = capsys.readouterr().out
    assert "Fast-forwarded your Studio source to" in out
    assert "Catch your source up:" not in out


def test_do_update_prints_nag_when_not_opted_in(tmp_path, monkeypatch, capsys):
    import run_phase

    source, consumer, _ = _installable_source_behind(tmp_path, monkeypatch)

    run_phase._do_update(_update_args(consumer))

    out = capsys.readouterr().out
    assert "Catch your source up:" in out
    assert "Fast-forwarded" not in out


def test_do_update_prints_couldnt_when_ff_blocked(tmp_path, monkeypatch, capsys):
    import run_phase

    source, consumer, _ = _installable_source_behind(tmp_path, monkeypatch)
    _write_update_toml(source.parent, "[update]\nauto_pull_source = true\n")
    tracked = source / "run_phase.py"
    tracked.write_text(tracked.read_text(encoding="utf-8") + "# local edit\n", encoding="utf-8")

    run_phase._do_update(_update_args(consumer))

    out = capsys.readouterr().out
    assert "Wanted to fast-forward your Studio source but couldn't:" in out
