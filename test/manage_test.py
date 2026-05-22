# SPDX-FileCopyrightText: 2026 Avient Corporation
#
# SPDX-License-Identifier: Apache-2.0

"""Tests for git_remote_azblob.manage — Doctor and ManageBranch.

NEW spec — the upstream project shipped manage.py with zero tests. These
tests define what the Azure version should do; S5 implements them.
"""

from __future__ import annotations

import datetime
from unittest.mock import MagicMock, patch

import pytest
from azure.core.exceptions import ResourceNotFoundError

from git_remote_azblob.manage import Doctor, ManageBranch

from .conftest import BRANCH, PREFIX, SHA1, SHA2, make_blob_props


# ---------------------------------------------------------------------------
# Doctor.analyze_repo
# ---------------------------------------------------------------------------


def test_doctor_analyze_repo_clean(container_mock, head_returns):
    """A clean repo: one bundle per ref, HEAD present and valid."""
    container_mock.list_blobs.return_value = iter(
        [
            make_blob_props(f"{PREFIX}/refs/heads/{BRANCH}/{SHA1}.bundle"),
            make_blob_props(f"{PREFIX}/HEAD"),
        ]
    )
    head_returns(b"refs/heads/%b" % BRANCH.encode())

    doctor = Doctor(container_mock, PREFIX)
    result = doctor.analyze_repo()

    assert PREFIX in result
    repo = result[PREFIX]
    assert f"refs/heads/{BRANCH}" in repo["refs"]
    assert len(repo["refs"][f"refs/heads/{BRANCH}"]["bundles"]) == 1
    assert repo["refs"][f"refs/heads/{BRANCH}"]["bundles"][0]["sha"] == SHA1
    assert repo["refs"][f"refs/heads/{BRANCH}"]["protected"] is False
    assert repo["HEAD"] == f"refs/heads/{BRANCH}"


def test_doctor_analyze_repo_detects_multiple_bundles(container_mock, head_returns):
    """Two bundles for the same ref must surface as a broken state."""
    container_mock.list_blobs.return_value = iter(
        [
            make_blob_props(f"{PREFIX}/refs/heads/{BRANCH}/{SHA1}.bundle"),
            make_blob_props(f"{PREFIX}/refs/heads/{BRANCH}/{SHA2}.bundle"),
            make_blob_props(f"{PREFIX}/HEAD"),
        ]
    )
    head_returns(b"refs/heads/%b" % BRANCH.encode())

    doctor = Doctor(container_mock, PREFIX)
    result = doctor.analyze_repo()

    bundles = result[PREFIX]["refs"][f"refs/heads/{BRANCH}"]["bundles"]
    assert len(bundles) == 2
    shas = {b["sha"] for b in bundles}
    assert shas == {SHA1, SHA2}


def test_doctor_analyze_repo_missing_head(container_mock):
    """No HEAD blob → HEAD reported as 'Missing'."""
    container_mock.list_blobs.return_value = iter(
        [make_blob_props(f"{PREFIX}/refs/heads/{BRANCH}/{SHA1}.bundle")]
    )

    doctor = Doctor(container_mock, PREFIX)
    result = doctor.analyze_repo()

    assert result[PREFIX]["HEAD"] == "Missing"


def test_doctor_analyze_repo_protected_branch(container_mock, head_returns):
    """A PROTECTED# sentinel must mark the ref as protected."""
    container_mock.list_blobs.return_value = iter(
        [
            make_blob_props(f"{PREFIX}/refs/heads/{BRANCH}/{SHA1}.bundle"),
            make_blob_props(f"{PREFIX}/refs/heads/{BRANCH}/PROTECTED#"),
            make_blob_props(f"{PREFIX}/HEAD"),
        ]
    )
    head_returns(b"refs/heads/%b" % BRANCH.encode())

    doctor = Doctor(container_mock, PREFIX)
    result = doctor.analyze_repo()

    assert result[PREFIX]["refs"][f"refs/heads/{BRANCH}"]["protected"] is True


# ---------------------------------------------------------------------------
# Doctor stale lock scanner
# ---------------------------------------------------------------------------


def test_doctor_stale_lock_scanner_finds_old_locks(container_mock):
    """Locks older than lock_ttl_seconds must be reported."""
    now = datetime.datetime.now(datetime.timezone.utc)
    old = now - datetime.timedelta(seconds=120)
    lock_key = f"{PREFIX}/refs/heads/{BRANCH}/LOCK#.lock"
    container_mock.list_blobs.return_value = iter(
        [make_blob_props(lock_key, last_modified=old)]
    )

    doctor = Doctor(container_mock, PREFIX, lock_ttl_seconds=60)
    stale = doctor.list_and_handle_stale_locks()

    assert any(key == lock_key for key, _age in stale)


def test_doctor_stale_lock_scanner_ignores_fresh_locks(container_mock):
    """Locks younger than lock_ttl_seconds must not be reported."""
    now = datetime.datetime.now(datetime.timezone.utc)
    fresh = now - datetime.timedelta(seconds=10)
    container_mock.list_blobs.return_value = iter(
        [
            make_blob_props(
                f"{PREFIX}/refs/heads/{BRANCH}/LOCK#.lock",
                last_modified=fresh,
            )
        ]
    )

    doctor = Doctor(container_mock, PREFIX, lock_ttl_seconds=60)
    stale = doctor.list_and_handle_stale_locks()

    assert stale == []


def test_doctor_stale_lock_scanner_deletes_when_flag_set(container_mock):
    """With delete_stale_locks=True, stale locks must be deleted."""
    now = datetime.datetime.now(datetime.timezone.utc)
    old = now - datetime.timedelta(seconds=120)
    lock_key = f"{PREFIX}/refs/heads/{BRANCH}/LOCK#.lock"
    container_mock.list_blobs.return_value = iter(
        [make_blob_props(lock_key, last_modified=old)]
    )

    doctor = Doctor(
        container_mock,
        PREFIX,
        lock_ttl_seconds=60,
        delete_stale_locks=True,
    )
    doctor.list_and_handle_stale_locks()

    assert container_mock._blob_clients[lock_key].delete_blob.call_count == 1


# ---------------------------------------------------------------------------
# Doctor interactive fixes
# ---------------------------------------------------------------------------


@patch("builtins.input", side_effect=["1", ""])
def test_doctor_fix_multiple_bundles_keeps_chosen(input_mock, container_mock):
    """User picks bundle #1; bundle #2 is removed (or moved if delete_bundle=False)."""
    repos = {
        PREFIX: {
            "refs": {
                f"refs/heads/{BRANCH}": {
                    "protected": False,
                    "bundles": [
                        {"sha": SHA1, "lastModified": datetime.datetime.now()},
                        {"sha": SHA2, "lastModified": datetime.datetime.now()},
                    ],
                }
            },
            "HEAD": f"refs/heads/{BRANCH}",
        }
    }

    doctor = Doctor(container_mock, PREFIX, delete_bundle=True)
    doctor.fix_multiple_bundles(repos, PREFIX, f"refs/heads/{BRANCH}")

    # Bundle SHA2 should be deleted (kept SHA1)
    sha2_key = f"{PREFIX}/refs/heads/{BRANCH}/{SHA2}.bundle"
    assert container_mock._blob_clients[sha2_key].delete_blob.call_count == 1


@patch("builtins.input", side_effect=["1"])
def test_doctor_fix_head_sets_chosen_ref(input_mock, container_mock):
    """User picks head #1; HEAD blob is written with that ref."""
    repos = {
        PREFIX: {
            "refs": {
                f"refs/heads/{BRANCH}": {"protected": False, "bundles": []},
                "refs/heads/main": {"protected": False, "bundles": []},
            },
            "HEAD": "Invalid",
        }
    }

    doctor = Doctor(container_mock, PREFIX)
    doctor.fix_head(repos, PREFIX)

    head_bc = container_mock._blob_clients[f"{PREFIX}/HEAD"]
    assert head_bc.upload_blob.call_count == 1


# ---------------------------------------------------------------------------
# ManageBranch
# ---------------------------------------------------------------------------


def test_manage_branch_get_content_lists_branch_blobs(container_mock):
    """ManageBranch.__init__ + the test body each call list_blobs, so use a
    callable side_effect that returns a fresh iterator on every call."""
    def list_blobs(name_starts_with=None, **_kwargs):
        return iter([make_blob_props(f"{PREFIX}/refs/heads/{BRANCH}/{SHA1}.bundle")])

    container_mock.list_blobs.side_effect = list_blobs

    mb = ManageBranch(container_mock, PREFIX, BRANCH)
    contents = mb.get_branch_content()

    assert len(contents) == 1


def test_manage_branch_missing_branch_raises_value_error(container_mock):
    """An empty branch (no blobs under its prefix) must raise ValueError."""
    container_mock.list_blobs.return_value = iter([])

    with pytest.raises(ValueError, match=BRANCH):
        ManageBranch(container_mock, PREFIX, BRANCH)


def test_manage_branch_protect_creates_sentinel(container_mock):
    container_mock.list_blobs.return_value = iter(
        [make_blob_props(f"{PREFIX}/refs/heads/{BRANCH}/{SHA1}.bundle")]
    )

    mb = ManageBranch(container_mock, PREFIX, BRANCH)
    mb.protect_branch()

    protected_key = f"{PREFIX}/refs/heads/{BRANCH}/PROTECTED#"
    assert container_mock._blob_clients[protected_key].upload_blob.call_count == 1


def test_manage_branch_unprotect_deletes_sentinel(container_mock):
    container_mock.list_blobs.return_value = iter(
        [make_blob_props(f"{PREFIX}/refs/heads/{BRANCH}/{SHA1}.bundle")]
    )

    mb = ManageBranch(container_mock, PREFIX, BRANCH)
    mb.unprotect_branch()

    protected_key = f"{PREFIX}/refs/heads/{BRANCH}/PROTECTED#"
    assert container_mock._blob_clients[protected_key].delete_blob.call_count == 1


@patch("builtins.input", side_effect=["yes"])
def test_manage_branch_delete_branch_confirms_then_deletes(input_mock, container_mock):
    """delete-branch must prompt for confirmation; "yes" → all blobs deleted."""
    def list_blobs(name_starts_with=None, **_kwargs):
        return iter(
            [
                make_blob_props(f"{PREFIX}/refs/heads/{BRANCH}/{SHA1}.bundle"),
                make_blob_props(f"{PREFIX}/refs/heads/{BRANCH}/PROTECTED#"),
            ]
        )

    container_mock.list_blobs.side_effect = list_blobs

    mb = ManageBranch(container_mock, PREFIX, BRANCH)
    mb.delete_branch()

    deletes = sum(
        b.delete_blob.call_count
        for b in container_mock._blob_clients.values()
    )
    assert deletes >= 2
