# SPDX-FileCopyrightText: 2026 Avient Corporation
#
# SPDX-License-Identifier: Apache-2.0

"""End-to-end tests that run ``git`` as a real subprocess against Azurite.

These exercise the full stack — git ↔ git-remote-azblob ↔ Azure SDK ↔ Azurite —
including the helper's stdin/stdout protocol, which the backend-level tests
in ``test_backend.py`` don't reach.

The container is created by the ``fresh_container`` fixture; the test then
configures a real local git repo, sets ``azblob://...`` as the remote, and
runs ``git push`` / ``git clone``. Successful round-trip = the helper is
correctly translating Git's wire protocol into Azure REST calls.
"""

from __future__ import annotations

import os
import subprocess

import pytest


def _run_git(*args, cwd, env=None, check=True):
    """Run a git command and return its CompletedProcess."""
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=env or os.environ.copy(),
        capture_output=True,
        text=True,
    )
    if check and result.returncode != 0:
        raise AssertionError(
            f"git {' '.join(args)} failed (rc={result.returncode})\n"
            f"stdout: {result.stdout}\n"
            f"stderr: {result.stderr}"
        )
    return result


def _git_env_for_subprocess():
    """Build the env that git subprocesses inherit.

    Adds the helper binaries to PATH and disables git config snooping
    (so the host's ~/.gitconfig doesn't leak into the test)."""
    env = os.environ.copy()
    venv_bin = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        ".venv",
        "bin",
    )
    env["PATH"] = f"{venv_bin}:{env.get('PATH', '')}"
    env["GIT_AUTHOR_NAME"] = "Test"
    env["GIT_AUTHOR_EMAIL"] = "test@example.invalid"
    env["GIT_COMMITTER_NAME"] = "Test"
    env["GIT_COMMITTER_EMAIL"] = "test@example.invalid"
    return env


def test_full_push_then_clone_roundtrip(fresh_container, tmp_path, azurite_env):
    """git init → commit → push → git clone in a fresh dir → file content matches."""
    container_name, _container = fresh_container
    env = _git_env_for_subprocess()

    # AZURE_STORAGE_CONNECTION_STRING from the azurite_env fixture is already
    # in os.environ via monkeypatch; copy into our subprocess env explicitly.
    env["AZURE_STORAGE_CONNECTION_STRING"] = azurite_env

    remote_url = f"azblob://{container_name}/team/repo"
    src = tmp_path / "src"
    src.mkdir()
    _run_git("init", "-b", "main", cwd=src, env=env)

    hello = src / "hello.txt"
    hello.write_text("end-to-end smoke\n")
    _run_git("add", "hello.txt", cwd=src, env=env)
    _run_git("commit", "-m", "initial", cwd=src, env=env)
    _run_git("remote", "add", "origin", remote_url, cwd=src, env=env)
    _run_git("push", "--set-upstream", "origin", "main", cwd=src, env=env)

    # Clone into a different dir and verify content
    dst = tmp_path / "dst"
    _run_git("clone", remote_url, str(dst), cwd=tmp_path, env=env)
    cloned = dst / "hello.txt"
    assert cloned.read_text() == "end-to-end smoke\n"


def test_second_push_replaces_old_bundle(fresh_container, tmp_path, azurite_env):
    """A second push deletes the old bundle and uploads a new one."""
    container_name, container = fresh_container
    env = _git_env_for_subprocess()
    env["AZURE_STORAGE_CONNECTION_STRING"] = azurite_env

    remote_url = f"azblob://{container_name}/team/repo"
    src = tmp_path / "src"
    src.mkdir()
    _run_git("init", "-b", "main", cwd=src, env=env)

    hello = src / "hello.txt"
    hello.write_text("first\n")
    _run_git("add", "hello.txt", cwd=src, env=env)
    _run_git("commit", "-m", "first", cwd=src, env=env)
    _run_git("remote", "add", "origin", remote_url, cwd=src, env=env)
    _run_git("push", "--set-upstream", "origin", "main", cwd=src, env=env)

    # Count bundle blobs after first push
    bundles_after_first = [
        b.name
        for b in container.list_blobs(
            name_starts_with="team/repo/refs/heads/main/"
        )
        if b.name.endswith(".bundle")
    ]
    assert len(bundles_after_first) == 1

    hello.write_text("first\nsecond\n")
    _run_git("commit", "-am", "second", cwd=src, env=env)
    _run_git("push", cwd=src, env=env)

    # Still exactly one bundle (old one deleted)
    bundles_after_second = [
        b.name
        for b in container.list_blobs(
            name_starts_with="team/repo/refs/heads/main/"
        )
        if b.name.endswith(".bundle")
    ]
    assert len(bundles_after_second) == 1
    assert bundles_after_second[0] != bundles_after_first[0]


def test_force_push_against_protected_is_refused(
    fresh_container, tmp_path, azurite_env, container_mock=None
):
    """A PROTECTED# sentinel must defeat ``git push --force``."""
    container_name, container = fresh_container
    env = _git_env_for_subprocess()
    env["AZURE_STORAGE_CONNECTION_STRING"] = azurite_env

    remote_url = f"azblob://{container_name}/team/repo"
    src = tmp_path / "src"
    src.mkdir()
    _run_git("init", "-b", "main", cwd=src, env=env)
    (src / "hello.txt").write_text("first\n")
    _run_git("add", "hello.txt", cwd=src, env=env)
    _run_git("commit", "-m", "first", cwd=src, env=env)
    _run_git("remote", "add", "origin", remote_url, cwd=src, env=env)
    _run_git("push", "--set-upstream", "origin", "main", cwd=src, env=env)

    # Mark the branch protected by planting the sentinel directly
    container.get_blob_client(
        "team/repo/refs/heads/main/PROTECTED#"
    ).upload_blob(b"", overwrite=True)

    # Make a divergent commit (amend) and try to force-push
    (src / "hello.txt").write_text("rewritten\n")
    _run_git("commit", "-a", "--amend", "--no-edit", cwd=src, env=env)
    result = _run_git("push", "--force", cwd=src, env=env, check=False)

    assert result.returncode != 0
    assert "rejected" in result.stderr.lower() or "not ancestor" in result.stderr.lower()
