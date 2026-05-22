# SPDX-FileCopyrightText: 2026 Avient Corporation
#
# SPDX-License-Identifier: Apache-2.0

"""Wire-level integration tests for AzBlobBackend against Azurite.

These verify behavior the unit-test mocks can't:
- The conditional-create lock actually serializes against the Azure REST API.
- Multipart upload/download produce identical bytes.
- The exception types and error codes our code catches match what the
  service really returns.

Auto-skipped if Azurite isn't running locally.
"""

from __future__ import annotations

import time

import pytest

from git_remote_azblob import build_container_client
from git_remote_azblob.backend import AzBlobBackend
from git_remote_azblob.enums import UriScheme


PREFIX = "team/repo"
BRANCH_REF = "refs/heads/main"
SHA1 = "c105d19ba64965d2c9d3d3246e7269059ef8bb8a"
SHA2 = "c105d19ba64965d2c9d3d3246e7269059ef8bb8b"


def _backend(container_name: str) -> AzBlobBackend:
    """Construct a backend the same way production code does — via the
    public ``build_container_client`` factory. This exercises the
    ``AZURE_STORAGE_CONNECTION_STRING`` path that ``azurite_env`` sets."""
    return AzBlobBackend(
        build_container_client(container_name),
        PREFIX,
        uri_scheme=UriScheme.AZBLOB,
        lock_ttl_seconds=2,  # small TTL so staleness tests are fast
    )


# ---------------------------------------------------------------------------
# Locking
# ---------------------------------------------------------------------------


def test_acquire_lock_creates_lock_blob(fresh_container):
    name, container = fresh_container
    backend = _backend(name)

    lock_key = backend.acquire_lock(BRANCH_REF)
    assert lock_key == f"{PREFIX}/{BRANCH_REF}/LOCK#.lock"

    # Verify the blob actually exists in Azurite
    props = container.get_blob_client(lock_key).get_blob_properties()
    assert props is not None


def test_acquire_lock_blocks_concurrent_within_ttl(fresh_container):
    """Conditional-create must reject a second acquire while a fresh lock
    exists. This is the core invariant of the per-ref lock and the test
    that the upstream s3 helper's `IfNoneMatch=*` semantics actually map
    to Azure's overwrite=False / ResourceExistsError flow."""
    name, _container = fresh_container
    backend = _backend(name)

    first = backend.acquire_lock(BRANCH_REF)
    assert first is not None

    second = backend.acquire_lock(BRANCH_REF)
    assert second is None  # contention rejected

    backend.release_lock(BRANCH_REF, first)


def test_acquire_lock_recovers_from_stale(fresh_container):
    """A stale lock (older than lock_ttl_seconds) must be transparently
    cleared so the second client can proceed. This is the path that lets
    a crashed-mid-push client not block the world."""
    name, _container = fresh_container
    backend = _backend(name)

    first = backend.acquire_lock(BRANCH_REF)
    assert first is not None

    # Wait past the TTL (we set it to 2s)
    time.sleep(2.5)

    second = backend.acquire_lock(BRANCH_REF)
    assert second == first  # same lock_key, reacquired after staleness clear

    backend.release_lock(BRANCH_REF, second)


def test_release_lock_is_idempotent(fresh_container):
    """Releasing a non-existent lock must not raise."""
    name, _container = fresh_container
    backend = _backend(name)

    lock_key = f"{PREFIX}/{BRANCH_REF}/LOCK#.lock"
    # Should not raise on a lock that was never acquired
    backend.release_lock(BRANCH_REF, lock_key)


# ---------------------------------------------------------------------------
# Bundle I/O
# ---------------------------------------------------------------------------


def test_put_and_get_bundle_roundtrip(fresh_container, tmp_path):
    name, _container = fresh_container
    backend = _backend(name)

    upload_path = tmp_path / "upload.bundle"
    upload_payload = b"GIT BUNDLE PAYLOAD " + b"x" * 1024
    upload_path.write_bytes(upload_payload)

    backend.put_bundle(BRANCH_REF, SHA1, str(upload_path))

    download_path = tmp_path / "download.bundle"
    backend.get_bundle(BRANCH_REF, SHA1, str(download_path))

    assert download_path.read_bytes() == upload_payload


def test_list_refs_returns_bundle_paths(fresh_container, tmp_path):
    name, _container = fresh_container
    backend = _backend(name)

    bundle = tmp_path / "b.bundle"
    bundle.write_bytes(b"dummy")
    backend.put_bundle(BRANCH_REF, SHA1, str(bundle))
    backend.put_bundle("refs/tags/v1", SHA2, str(bundle))

    refs = backend.list_refs()
    assert f"refs/heads/main/{SHA1}.bundle" in refs
    assert f"refs/tags/v1/{SHA2}.bundle" in refs


def test_get_bundles_for_ref_filters_correctly(fresh_container, tmp_path):
    """list filter must exclude PROTECTED# and lock blobs, return only bundles."""
    name, container = fresh_container
    backend = _backend(name)

    bundle = tmp_path / "b.bundle"
    bundle.write_bytes(b"dummy")
    backend.put_bundle(BRANCH_REF, SHA1, str(bundle))

    # Plant a PROTECTED# sentinel and a lock at the same ref prefix
    container.get_blob_client(
        f"{PREFIX}/{BRANCH_REF}/PROTECTED#"
    ).upload_blob(b"", overwrite=True)
    container.get_blob_client(
        f"{PREFIX}/{BRANCH_REF}/LOCK#.lock"
    ).upload_blob(b"", overwrite=True)

    bundles = backend.get_bundles_for_ref(BRANCH_REF)
    names = [b.name for b in bundles]
    assert len(bundles) == 1
    assert any(n.endswith(f"/{SHA1}.bundle") for n in names)


# ---------------------------------------------------------------------------
# HEAD
# ---------------------------------------------------------------------------


def test_init_remote_head_creates_when_missing(fresh_container):
    name, container = fresh_container
    backend = _backend(name)

    backend.init_remote_head(BRANCH_REF)

    head_blob = container.get_blob_client(f"{PREFIX}/HEAD")
    content = head_blob.download_blob().readall().decode("utf-8")
    assert content == BRANCH_REF


def test_init_remote_head_is_idempotent_when_present(fresh_container):
    """Second init must not overwrite an existing HEAD."""
    name, container = fresh_container
    backend = _backend(name)

    backend.init_remote_head(BRANCH_REF)
    # Manually overwrite HEAD with a different value
    container.get_blob_client(f"{PREFIX}/HEAD").upload_blob(
        b"refs/heads/develop", overwrite=True
    )

    backend.init_remote_head(BRANCH_REF)  # should NOT change HEAD

    content = (
        container.get_blob_client(f"{PREFIX}/HEAD")
        .download_blob()
        .readall()
        .decode("utf-8")
    )
    assert content == "refs/heads/develop"


# ---------------------------------------------------------------------------
# Ref deletion
# ---------------------------------------------------------------------------


def test_remove_remote_ref_deletes_single_bundle(fresh_container, tmp_path):
    name, _container = fresh_container
    backend = _backend(name)

    bundle = tmp_path / "b.bundle"
    bundle.write_bytes(b"dummy")
    backend.put_bundle(BRANCH_REF, SHA1, str(bundle))

    result = backend.remove_remote_ref(BRANCH_REF)
    assert result.startswith("ok")

    bundles_after = backend.get_bundles_for_ref(BRANCH_REF)
    assert bundles_after == []


def test_remove_remote_ref_not_found_returns_error(fresh_container):
    name, _container = fresh_container
    backend = _backend(name)

    result = backend.remove_remote_ref("refs/heads/nonexistent")
    assert "not found" in result
