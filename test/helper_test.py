# SPDX-FileCopyrightText: 2023-present Amazon.com, Inc. or its affiliates
# SPDX-FileCopyrightText: 2026 Avient Corporation
#
# SPDX-License-Identifier: Apache-2.0

"""Translated from upstream remote_test.py (test/_legacy/remote_test.py.s3).

Tests target ``AzBlobBackend`` + ``AzBlobRemoteHelper`` constructed against a
mocked ``ContainerClient`` (see conftest.py). All tests are RED in this sprint
because the backend and helper methods raise NotImplementedError; S4 makes
them GREEN.
"""

from __future__ import annotations

import datetime
import tempfile
import threading
from io import StringIO
from unittest.mock import MagicMock, patch

import pytest
from azure.core.exceptions import (
    HttpResponseError,
    ResourceExistsError,
    ResourceNotFoundError,
)

from git_remote_azblob import UriScheme
from git_remote_azblob.backend import AzBlobBackend
from git_remote_azblob.helper import AzBlobRemoteHelper

from .conftest import (
    ARCHIVE_SUFFIX,
    BRANCH,
    BUNDLE_SUFFIX,
    CONTAINER,
    MOCK_ARCHIVE_CONTENT,
    MOCK_BUNDLE_CONTENT,
    PREFIX,
    SHA1,
    SHA2,
    make_blob_props,
    make_list_blobs,
)


def build_helper(container, prefix=PREFIX, scheme=UriScheme.AZBLOB):
    """Construct backend + helper from a container mock."""
    backend = AzBlobBackend(container, prefix, uri_scheme=scheme)
    return AzBlobRemoteHelper(backend), backend


def lock_upload_calls(blob_clients: dict) -> list:
    """Collect all upload_blob calls across blob clients whose name ends in
    ``.lock``. The upstream tests filtered S3 ``put_object`` calls by Key
    suffix; the Azure equivalent is to look at the per-blob mocks."""
    out = []
    for name, blob in blob_clients.items():
        if name.endswith(".lock"):
            out.extend(blob.upload_blob.call_args_list)
    return out


def non_lock_uploads(blob_clients: dict) -> list:
    return [
        (name, call)
        for name, blob in blob_clients.items()
        if not name.endswith(".lock")
        for call in blob.upload_blob.call_args_list
    ]


def non_lock_deletes(blob_clients: dict) -> list:
    return [
        (name, call)
        for name, blob in blob_clients.items()
        if not name.endswith(".lock")
        for call in blob.delete_blob.call_args_list
    ]


# ---------------------------------------------------------------------------
# cmd_list family
# ---------------------------------------------------------------------------


@patch("sys.stdout", new_callable=StringIO)
def test_cmd_list(stdout_mock, container_mock, head_returns):
    helper, _ = build_helper(container_mock)
    container_mock.list_blobs.side_effect = make_list_blobs(shas=[SHA1])
    head_returns(b"refs/heads/%b" % BRANCH.encode())

    helper.cmd_list()

    assert (
        f"@refs/heads/{BRANCH} HEAD\n{SHA1} refs/heads/{BRANCH}\n\n"
        == stdout_mock.getvalue()
    )


def test_list_refs(container_mock):
    helper, backend = build_helper(container_mock, prefix="nested/test_prefix")
    container_mock.list_blobs.return_value = iter(
        [
            make_blob_props(
                f"nested/test_prefix/refs/heads/{BRANCH}/{SHA1}.bundle"
            ),
            make_blob_props(f"nested/test_prefix/refs/tags/v1/{SHA1}.bundle"),
        ]
    )

    refs = backend.list_refs()

    assert len(refs) == 2
    assert f"refs/heads/{BRANCH}/{SHA1}.bundle" in refs
    assert f"refs/tags/v1/{SHA1}.bundle" in refs


@patch("sys.stdout", new_callable=StringIO)
def test_cmd_list_nested_prefix(stdout_mock, container_mock, head_returns):
    helper, _ = build_helper(container_mock, prefix="nested/test_prefix")
    container_mock.list_blobs.return_value = iter(
        [
            make_blob_props(
                f"nested/test_prefix/refs/heads/{BRANCH}/{SHA1}.bundle"
            ),
            make_blob_props("nested/test_prefix/HEAD"),
        ]
    )
    head_returns(
        b"refs/heads/%b" % BRANCH.encode(),
        head_key="nested/test_prefix/HEAD",
    )

    helper.cmd_list()

    assert (
        f"@refs/heads/{BRANCH} HEAD\n{SHA1} refs/heads/{BRANCH}\n\n"
        == stdout_mock.getvalue()
    )


@patch("sys.stdout", new_callable=StringIO)
def test_cmd_list_no_head(stdout_mock, container_mock, head_missing):
    helper, _ = build_helper(container_mock)
    container_mock.list_blobs.side_effect = make_list_blobs(
        shas=[SHA1], include_head=False
    )
    head_missing()

    helper.cmd_list()

    assert f"{SHA1} refs/heads/{BRANCH}\n\n" == stdout_mock.getvalue()


@patch("sys.stdout", new_callable=StringIO)
def test_cmd_list_with_head_not_existing_ref(stdout_mock, container_mock, head_returns):
    helper, _ = build_helper(container_mock)
    container_mock.list_blobs.side_effect = make_list_blobs(shas=[SHA1])
    head_returns(b"refs/heads/master")

    helper.cmd_list()

    assert f"{SHA1} refs/heads/{BRANCH}\n\n" == stdout_mock.getvalue()


@patch("sys.stdout", new_callable=StringIO)
def test_cmd_list_protected_branch(stdout_mock, container_mock, head_returns):
    helper, _ = build_helper(container_mock)
    container_mock.list_blobs.side_effect = make_list_blobs(
        shas=[SHA1], protected=True
    )
    head_returns(b"refs/heads/%b" % BRANCH.encode())

    helper.cmd_list()

    assert (
        f"@refs/heads/{BRANCH} HEAD\n{SHA1} refs/heads/{BRANCH}\n\n"
        == stdout_mock.getvalue()
    )


# ---------------------------------------------------------------------------
# cmd_push family
# ---------------------------------------------------------------------------


def _stage_bundle_file(suffix=BUNDLE_SUFFIX, content=MOCK_BUNDLE_CONTENT):
    temp_dir = tempfile.mkdtemp("test_temp")
    f = tempfile.NamedTemporaryFile(dir=temp_dir, suffix=suffix, delete=False)
    with open(f.name, "wb") as fh:
        fh.write(content)
    return f.name


@patch("git_remote_azblob.git.is_ancestor")
@patch("git_remote_azblob.git.rev_parse")
@patch("git_remote_azblob.git.bundle")
def test_cmd_push_no_force_unprotected_ancestor(
    bundle_mock, rev_parse_mock, is_ancestor_mock, container_mock
):
    helper, _ = build_helper(container_mock)
    rev_parse_mock.return_value = SHA1
    bundle_mock.return_value = _stage_bundle_file()
    container_mock.list_blobs.side_effect = make_list_blobs(
        shas=[SHA1], protected=True
    )
    is_ancestor_mock.return_value = True

    res = helper.cmd_push(f"push refs/heads/{BRANCH}:refs/heads/{BRANCH}")

    uploads = non_lock_uploads(container_mock._blob_clients)
    deletes = non_lock_deletes(container_mock._blob_clients)
    assert len(uploads) == 1
    assert len(deletes) == 1
    assert res == (f"ok refs/heads/{BRANCH}\n")


@patch("git_remote_azblob.git.archive")
@patch("git_remote_azblob.git.is_ancestor")
@patch("git_remote_azblob.git.rev_parse")
@patch("git_remote_azblob.git.bundle")
def test_cmd_push_no_force_unprotected_ancestor_azblob_zip(
    bundle_mock, rev_parse_mock, is_ancestor_mock, archive_mock, container_mock
):
    helper, _ = build_helper(container_mock, scheme=UriScheme.AZBLOB_ZIP)
    rev_parse_mock.return_value = SHA1
    bundle_mock.return_value = _stage_bundle_file()
    archive_mock.return_value = _stage_bundle_file(
        suffix=ARCHIVE_SUFFIX, content=MOCK_ARCHIVE_CONTENT
    )
    container_mock.list_blobs.side_effect = make_list_blobs(
        shas=[SHA1], protected=True
    )
    is_ancestor_mock.return_value = True

    res = helper.cmd_push(f"push refs/heads/{BRANCH}:refs/heads/{BRANCH}")

    uploads = non_lock_uploads(container_mock._blob_clients)
    deletes = non_lock_deletes(container_mock._blob_clients)
    assert len(uploads) == 2  # bundle + zip
    assert len(deletes) == 1
    assert res == (f"ok refs/heads/{BRANCH}\n")


@patch("git_remote_azblob.git.is_ancestor")
@patch("git_remote_azblob.git.rev_parse")
@patch("git_remote_azblob.git.bundle")
def test_cmd_push_no_force_unprotected_no_ancestor(
    bundle_mock, rev_parse_mock, is_ancestor_mock, container_mock
):
    helper, _ = build_helper(container_mock)
    rev_parse_mock.return_value = SHA1
    bundle_mock.return_value = _stage_bundle_file()
    container_mock.list_blobs.side_effect = make_list_blobs(shas=[SHA2])
    is_ancestor_mock.return_value = False

    res = helper.cmd_push(f"push refs/heads/{BRANCH}:refs/heads/{BRANCH}")

    uploads = non_lock_uploads(container_mock._blob_clients)
    assert len(uploads) == 0
    # No deletes at all (locks or otherwise)
    assert all(
        b.delete_blob.call_count == 0
        for b in container_mock._blob_clients.values()
    )
    assert res.startswith("error")


@patch("git_remote_azblob.git.is_ancestor")
@patch("git_remote_azblob.git.rev_parse")
@patch("git_remote_azblob.git.bundle")
def test_cmd_push_force_no_ancestor(
    bundle_mock, rev_parse_mock, is_ancestor_mock, container_mock
):
    helper, _ = build_helper(container_mock)
    rev_parse_mock.return_value = SHA1
    bundle_mock.return_value = _stage_bundle_file()
    container_mock.list_blobs.side_effect = make_list_blobs(shas=[SHA2])
    is_ancestor_mock.return_value = False

    res = helper.cmd_push(f"push +refs/heads/{BRANCH}:refs/heads/{BRANCH}")

    uploads = non_lock_uploads(container_mock._blob_clients)
    deletes = non_lock_deletes(container_mock._blob_clients)
    assert len(uploads) == 1
    assert len(deletes) == 1
    assert res.startswith("ok")


@patch("git_remote_azblob.git.archive")
@patch("git_remote_azblob.git.is_ancestor")
@patch("git_remote_azblob.git.rev_parse")
@patch("git_remote_azblob.git.bundle")
def test_cmd_push_force_no_ancestor_azblob_zip(
    bundle_mock, rev_parse_mock, is_ancestor_mock, archive_mock, container_mock
):
    helper, _ = build_helper(container_mock, scheme=UriScheme.AZBLOB_ZIP)
    rev_parse_mock.return_value = SHA1
    bundle_mock.return_value = _stage_bundle_file()
    archive_mock.return_value = _stage_bundle_file(
        suffix=ARCHIVE_SUFFIX, content=MOCK_ARCHIVE_CONTENT
    )
    container_mock.list_blobs.side_effect = make_list_blobs(shas=[SHA2])
    is_ancestor_mock.return_value = False

    res = helper.cmd_push(f"push +refs/heads/{BRANCH}:refs/heads/{BRANCH}")

    uploads = non_lock_uploads(container_mock._blob_clients)
    deletes = non_lock_deletes(container_mock._blob_clients)
    assert len(uploads) == 2  # bundle + zip
    assert len(deletes) == 1
    assert res.startswith("ok")


@patch("git_remote_azblob.git.is_ancestor")
@patch("git_remote_azblob.git.rev_parse")
@patch("git_remote_azblob.git.bundle")
def test_cmd_push_force_no_ancestor_protected(
    bundle_mock, rev_parse_mock, is_ancestor_mock, container_mock
):
    """Force push must be ignored against a protected branch."""
    helper, _ = build_helper(container_mock)
    rev_parse_mock.return_value = SHA1
    bundle_mock.return_value = _stage_bundle_file()
    container_mock.list_blobs.side_effect = make_list_blobs(
        shas=[SHA2], protected=True
    )
    is_ancestor_mock.return_value = False

    res = helper.cmd_push(f"push +refs/heads/{BRANCH}:refs/heads/{BRANCH}")

    uploads = non_lock_uploads(container_mock._blob_clients)
    assert len(uploads) == 0
    assert all(
        b.delete_blob.call_count == 0
        for b in container_mock._blob_clients.values()
    )
    assert res.startswith("error")


@patch("git_remote_azblob.git.is_ancestor")
@patch("git_remote_azblob.git.rev_parse")
@patch("git_remote_azblob.git.bundle")
def test_cmd_push_empty_container(
    bundle_mock, rev_parse_mock, is_ancestor_mock, container_mock
):
    """First push into an empty container — no existing bundle, HEAD missing,
    expect bundle + HEAD to be created."""
    helper, _ = build_helper(container_mock)
    rev_parse_mock.return_value = SHA1
    bundle_mock.return_value = _stage_bundle_file()
    container_mock.list_blobs.return_value = iter([])
    # HEAD probe should fail (so init_remote_head writes it)
    head_bc = container_mock.get_blob_client(f"{PREFIX}/HEAD")
    head_bc.get_blob_properties.side_effect = ResourceNotFoundError("no HEAD")
    is_ancestor_mock.return_value = False

    res = helper.cmd_push(f"push refs/heads/{BRANCH}:refs/heads/{BRANCH}")

    uploads = non_lock_uploads(container_mock._blob_clients)
    deletes = non_lock_deletes(container_mock._blob_clients)
    assert len(uploads) == 2  # bundle + HEAD init
    assert len(deletes) == 0
    assert res.startswith("ok")


@patch("git_remote_azblob.git.archive")
@patch("git_remote_azblob.git.is_ancestor")
@patch("git_remote_azblob.git.rev_parse")
@patch("git_remote_azblob.git.bundle")
def test_cmd_push_empty_container_azblob_zip(
    bundle_mock, rev_parse_mock, is_ancestor_mock, archive_mock, container_mock
):
    helper, _ = build_helper(container_mock, scheme=UriScheme.AZBLOB_ZIP)
    rev_parse_mock.return_value = SHA1
    bundle_mock.return_value = _stage_bundle_file()
    archive_mock.return_value = _stage_bundle_file(
        suffix=ARCHIVE_SUFFIX, content=MOCK_ARCHIVE_CONTENT
    )
    container_mock.list_blobs.return_value = iter([])
    head_bc = container_mock.get_blob_client(f"{PREFIX}/HEAD")
    head_bc.get_blob_properties.side_effect = ResourceNotFoundError("no HEAD")
    is_ancestor_mock.return_value = False

    res = helper.cmd_push(f"push refs/heads/{BRANCH}:refs/heads/{BRANCH}")

    uploads = non_lock_uploads(container_mock._blob_clients)
    deletes = non_lock_deletes(container_mock._blob_clients)
    assert len(uploads) == 3  # bundle + HEAD init + zip
    assert len(deletes) == 0
    assert res.startswith("ok")


@patch("git_remote_azblob.git.archive")
@patch("git_remote_azblob.git.is_ancestor")
@patch("git_remote_azblob.git.rev_parse")
@patch("git_remote_azblob.git.bundle")
@patch("git_remote_azblob.git.get_last_commit_message")
def test_cmd_push_azblob_zip_upload_params(
    get_last_commit_message_mock,
    bundle_mock,
    rev_parse_mock,
    is_ancestor_mock,
    archive_mock,
    container_mock,
):
    """The zip blob must carry commit-message metadata so downstream
    deploy consumers can identify revisions."""
    helper, _ = build_helper(container_mock, scheme=UriScheme.AZBLOB_ZIP)
    rev_parse_mock.return_value = SHA1
    get_last_commit_message_mock.return_value = "test commit message"
    bundle_mock.return_value = _stage_bundle_file()
    archive_mock.return_value = _stage_bundle_file(
        suffix=ARCHIVE_SUFFIX, content=MOCK_ARCHIVE_CONTENT
    )
    container_mock.list_blobs.side_effect = make_list_blobs(shas=[SHA2])
    is_ancestor_mock.return_value = True

    helper.cmd_push(f"push refs/heads/{BRANCH}:refs/heads/{BRANCH}")

    # Find the per-blob mocks for the bundle and zip
    bundle_key = f"{PREFIX}/refs/heads/{BRANCH}/{SHA1}.bundle"
    zip_key = f"{PREFIX}/refs/heads/{BRANCH}/repo.zip"
    assert container_mock._blob_clients[bundle_key].upload_blob.called
    zip_call = container_mock._blob_clients[zip_key].upload_blob.call_args
    # Azure SDK takes metadata as a keyword argument
    metadata = zip_call.kwargs.get("metadata", {})
    assert metadata.get("codepipeline-artifact-revision-summary") == "test commit message"


@patch("git_remote_azblob.git.is_ancestor")
@patch("git_remote_azblob.git.rev_parse")
@patch("git_remote_azblob.git.bundle")
def test_cmd_push_multiple_heads(
    bundle_mock, rev_parse_mock, is_ancestor_mock, container_mock
):
    """When the ref has multiple bundles upstream (broken state), push must
    refuse and tell the user to run doctor."""
    helper, _ = build_helper(container_mock)
    rev_parse_mock.return_value = SHA1
    bundle_mock.return_value = _stage_bundle_file()
    container_mock.list_blobs.side_effect = make_list_blobs(shas=[SHA1, SHA2])
    is_ancestor_mock.return_value = False

    res = helper.cmd_push(f"push refs/heads/{BRANCH}:refs/heads/{BRANCH}")

    uploads = non_lock_uploads(container_mock._blob_clients)
    assert len(uploads) == 0
    assert all(
        b.delete_blob.call_count == 0
        for b in container_mock._blob_clients.values()
    )
    assert res.startswith("error")


# ---------------------------------------------------------------------------
# cmd_fetch
# ---------------------------------------------------------------------------


@patch("git_remote_azblob.git.unbundle")
def test_cmd_fetch(unbundle_mock, container_mock):
    helper, _ = build_helper(container_mock)
    helper.cmd_fetch(f"fetch {SHA1} refs/heads/{BRANCH}")

    unbundle_mock.assert_called_once()
    bundle_key = f"{PREFIX}/refs/heads/{BRANCH}/{SHA1}.bundle"
    assert container_mock._blob_clients[bundle_key].download_blob.call_count == 1


@patch("git_remote_azblob.git.unbundle")
def test_cmd_fetch_same_ref(unbundle_mock, container_mock):
    """Fetching the same sha twice should be deduped — download only once."""
    helper, _ = build_helper(container_mock)
    helper.cmd_fetch(f"fetch {SHA1} refs/heads/{BRANCH}")
    helper.cmd_fetch(f"fetch {SHA1} refs/heads/{BRANCH}")

    unbundle_mock.assert_called_once()
    bundle_key = f"{PREFIX}/refs/heads/{BRANCH}/{SHA1}.bundle"
    assert container_mock._blob_clients[bundle_key].download_blob.call_count == 1


# ---------------------------------------------------------------------------
# cmd_option, cmd_capabilities
# ---------------------------------------------------------------------------


@patch("sys.stdout", new_callable=StringIO)
def test_cmd_option(stdout_mock, container_mock):
    helper, _ = build_helper(container_mock)
    helper.cmd_option("option verbosity 2")
    assert stdout_mock.getvalue().startswith("ok\n")
    helper.cmd_option("option concurrency 1")
    assert stdout_mock.getvalue().endswith("unsupported\n")


@patch("sys.stdout", new_callable=StringIO)
def test_cmd_capabilities(stdout_mock, container_mock):
    helper, _ = build_helper(container_mock)
    helper.cmd_capabilities()
    out = stdout_mock.getvalue()
    assert "fetch" in out
    assert "option" in out
    assert "push" in out


# ---------------------------------------------------------------------------
# cmd_push delete (push :ref form)
# ---------------------------------------------------------------------------


def test_cmd_push_delete(container_mock):
    helper, _ = build_helper(container_mock)
    container_mock.list_blobs.return_value = iter(
        [make_blob_props(f"{PREFIX}/refs/heads/{BRANCH}/{SHA1}.bundle")]
    )

    res = helper.cmd_push(f"push :refs/heads/{BRANCH}")

    bundle_key = f"{PREFIX}/refs/heads/{BRANCH}/{SHA1}.bundle"
    assert container_mock._blob_clients[bundle_key].delete_blob.call_count == 1
    assert res == (f"ok refs/heads/{BRANCH}\n")


def test_cmd_push_delete_azblob_zip(container_mock):
    helper, _ = build_helper(container_mock, scheme=UriScheme.AZBLOB_ZIP)
    container_mock.list_blobs.return_value = iter(
        [
            make_blob_props(f"{PREFIX}/refs/heads/{BRANCH}/{SHA1}.bundle"),
            make_blob_props(f"{PREFIX}/refs/heads/{BRANCH}/repo.zip"),
        ]
    )

    res = helper.cmd_push(f"push :refs/heads/{BRANCH}")

    bundle_key = f"{PREFIX}/refs/heads/{BRANCH}/{SHA1}.bundle"
    zip_key = f"{PREFIX}/refs/heads/{BRANCH}/repo.zip"
    assert container_mock._blob_clients[bundle_key].delete_blob.call_count == 1
    assert container_mock._blob_clients[zip_key].delete_blob.call_count == 1
    assert res == (f"ok refs/heads/{BRANCH}\n")


def test_cmd_push_delete_fails_with_multiple_heads(container_mock):
    helper, _ = build_helper(container_mock)
    container_mock.list_blobs.return_value = iter(
        [
            make_blob_props(f"{PREFIX}/refs/heads/{BRANCH}/{SHA1}.bundle"),
            make_blob_props(f"{PREFIX}/refs/heads/{BRANCH}/{SHA2}.bundle"),
        ]
    )

    res = helper.cmd_push(f"push :refs/heads/{BRANCH}")

    assert all(
        b.delete_blob.call_count == 0
        for b in container_mock._blob_clients.values()
    )
    assert res.startswith("error")


def test_cmd_push_delete_fails_with_multiple_heads_azblob_zip(container_mock):
    helper, _ = build_helper(container_mock, scheme=UriScheme.AZBLOB_ZIP)
    container_mock.list_blobs.return_value = iter(
        [
            make_blob_props(f"{PREFIX}/refs/heads/{BRANCH}/{SHA1}.bundle"),
            make_blob_props(f"{PREFIX}/refs/heads/{BRANCH}/{SHA2}.bundle"),
            make_blob_props(f"{PREFIX}/refs/heads/{BRANCH}/repo.zip"),
        ]
    )

    res = helper.cmd_push(f"push :refs/heads/{BRANCH}")

    assert all(
        b.delete_blob.call_count == 0
        for b in container_mock._blob_clients.values()
    )
    assert res.startswith("error")


# ---------------------------------------------------------------------------
# Lock contention and staleness
# ---------------------------------------------------------------------------


@patch("git_remote_azblob.git.bundle")
@patch("git_remote_azblob.git.rev_parse")
def test_simultaneous_pushes_single_bundle_remains(
    rev_parse_mock, bundle_mock, container_mock
):
    """Two concurrent pushes from different threads against the same ref.
    With per-ref locking, exactly one should land its bundle; the other
    should fail to acquire the lock.

    This test simulates Azure's If-None-Match: * via
    ``ResourceExistsError`` raised by the upload_blob mock when a lock
    already exists.
    """
    helper, _ = build_helper(container_mock)

    storage: dict[str, bytes] = {}
    lock_keys: list[str] = []
    storage_lock = threading.Lock()

    def list_blobs_side_effect(name_starts_with=None, **_kwargs):
        with storage_lock:
            return iter(
                [
                    make_blob_props(k)
                    for k in list(storage.keys()) + list(lock_keys)
                    if name_starts_with is None or k.startswith(name_starts_with)
                ]
            )

    def make_blob_client_side_effect(name):
        if name not in container_mock._blob_clients:
            blob = MagicMock(name=f"BlobClient[{name}]")

            def upload_blob(data, overwrite=False, **kwargs):
                with storage_lock:
                    if name.endswith(".lock") and not overwrite:
                        if name in lock_keys:
                            raise ResourceExistsError(
                                "Blob already exists",
                                response=MagicMock(status_code=409),
                            )
                        lock_keys.append(name)
                    else:
                        body = data.read() if hasattr(data, "read") else data or b""
                        storage[name] = body

            def delete_blob(**_kwargs):
                with storage_lock:
                    storage.pop(name, None)
                    try:
                        lock_keys.remove(name)
                    except ValueError:
                        pass

            def get_blob_properties():
                with storage_lock:
                    if name in lock_keys or name in storage:
                        return make_blob_props(name)
                raise ResourceNotFoundError(f"{name} not found")

            blob.upload_blob.side_effect = upload_blob
            blob.delete_blob.side_effect = delete_blob
            blob.get_blob_properties.side_effect = get_blob_properties
            container_mock._blob_clients[name] = blob
        return container_mock._blob_clients[name]

    container_mock.list_blobs.side_effect = list_blobs_side_effect
    container_mock.get_blob_client.side_effect = make_blob_client_side_effect

    def rev_parse_side_effect(local_ref: str):
        return SHA1 if "branch1" in local_ref else SHA2

    rev_parse_mock.side_effect = rev_parse_side_effect

    def bundle_side_effect(folder, sha, ref):
        return _stage_bundle_file()

    bundle_mock.side_effect = bundle_side_effect

    remote_ref = f"refs/heads/{BRANCH}"
    t1 = threading.Thread(
        target=helper.cmd_push, args=(f"push refs/heads/branch1:{remote_ref}",)
    )
    t2 = threading.Thread(
        target=helper.cmd_push, args=(f"push refs/heads/branch2:{remote_ref}",)
    )
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    with storage_lock:
        bundles = [
            k
            for k in storage
            if k.startswith(f"{PREFIX}/{remote_ref}/") and k.endswith(".bundle")
        ]
    assert len(bundles) == 1
    assert bundles[0].endswith(f"/{SHA1}.bundle") or bundles[0].endswith(
        f"/{SHA2}.bundle"
    )


def test_acquire_lock_deletes_stale_and_reacquires(container_mock):
    """If the existing lock is older than lock_ttl_seconds, the backend
    should delete it and re-acquire."""
    helper, backend = build_helper(container_mock)
    backend.lock_ttl_seconds = 60

    attempts = {"count": 0}
    lock_key = f"{PREFIX}/refs/heads/{BRANCH}/LOCK#.lock"
    lock_bc = container_mock.get_blob_client(lock_key)

    def upload_blob_side_effect(data, overwrite=False, **kwargs):
        if not overwrite and attempts["count"] == 0:
            attempts["count"] += 1
            raise ResourceExistsError(
                "Lock exists", response=MagicMock(status_code=409)
            )
        return None

    # Existing lock is 120s old (stale per the 60s TTL)
    stale_props = make_blob_props(
        lock_key,
        last_modified=datetime.datetime.now(datetime.timezone.utc)
        - datetime.timedelta(seconds=120),
    )

    lock_bc.upload_blob.side_effect = upload_blob_side_effect
    lock_bc.get_blob_properties.return_value = stale_props
    lock_bc.delete_blob.return_value = None

    acquired = backend.acquire_lock(f"refs/heads/{BRANCH}")
    assert acquired == lock_key

    # Stale lock was deleted exactly once
    assert lock_bc.delete_blob.call_count == 1
    # Two upload attempts: initial fail + retry after staleness clear
    assert lock_bc.upload_blob.call_count >= 2
