# SPDX-FileCopyrightText: 2023-present Amazon.com, Inc. or its affiliates
# SPDX-FileCopyrightText: 2026 Avient Corporation
#
# SPDX-License-Identifier: Apache-2.0

"""Pure storage backend for Azure Blob git remotes.

This module owns the storage side of the git-remote-azblob design split:
- ``AzBlobBackend`` knows about the bundle layout (``<prefix>/refs/heads/...``),
  HEAD blobs, ``PROTECTED#`` sentinels, and ``LOCK#.lock`` files.
- It has no concept of Git's remote-helper stdin/stdout protocol — that lives
  in ``helper.py``.

Keeping this split clean lets a future GCC High-native git HTTPS API import
``AzBlobBackend`` directly and serve the same on-blob layout to a different
protocol surface.

All methods are stubs in this sprint; implementation lands in S4.
"""

from typing import Optional

from .enums import UriScheme

DEFAULT_LOCK_TTL_SECONDS = 60


class ContainerNotFoundError(Exception):
    """Raised when the configured container does not exist."""

    def __init__(self, container: str):
        self.container = container
        super().__init__(f"Container {container} not found.")


class NotAuthorizedError(Exception):
    """Raised when the caller lacks data-plane permission on the container."""

    def __init__(self, action: str, container: str):
        self.action = action
        self.container = container
        super().__init__(
            f"Not authorized to perform {action} on container {container}."
        )


class AzBlobBackend:
    """Storage-layer operations for an Azure Blob-backed git remote.

    Accepts an already-constructed ``ContainerClient`` so that authentication
    and sovereign-cloud endpoint resolution are handled outside this class
    (see ``git_remote_azblob._client``).
    """

    def __init__(
        self,
        container_client,
        prefix: str,
        uri_scheme: UriScheme = UriScheme.AZBLOB,
        lock_ttl_seconds: int = DEFAULT_LOCK_TTL_SECONDS,
    ) -> None:
        self.container = container_client
        self.prefix = prefix
        self.uri_scheme = uri_scheme
        self.lock_ttl_seconds = lock_ttl_seconds

    # --- ref enumeration --------------------------------------------------

    def list_refs(self) -> list[str]:
        """Return ``<ref>/<sha>.bundle`` paths under ``self.prefix``,
        newest first. Implementation lands in S4."""
        raise NotImplementedError("AzBlobBackend.list_refs — S4")

    def get_bundles_for_ref(self, remote_ref: str) -> list:
        """List bundle blobs under ``<prefix>/<remote_ref>/``, excluding
        ``PROTECTED#`` sentinels, ``.zip`` archives, and ``.lock`` files.
        Implementation lands in S4."""
        raise NotImplementedError("AzBlobBackend.get_bundles_for_ref — S4")

    # --- bundle I/O -------------------------------------------------------

    def get_bundle(self, remote_ref: str, sha: str, output_path: str) -> None:
        """Download ``<prefix>/<remote_ref>/<sha>.bundle`` to ``output_path``.
        Uses multipart concurrency. Implementation lands in S4."""
        raise NotImplementedError("AzBlobBackend.get_bundle — S4")

    def put_bundle(self, remote_ref: str, sha: str, source_path: str) -> None:
        """Upload ``source_path`` to ``<prefix>/<remote_ref>/<sha>.bundle``.
        Implementation lands in S4."""
        raise NotImplementedError("AzBlobBackend.put_bundle — S4")

    def put_zip_archive(
        self, remote_ref: str, sha: str, source_path: str, commit_msg: str
    ) -> None:
        """For ``AZBLOB_ZIP`` scheme: upload ``source_path`` as
        ``<prefix>/<remote_ref>/repo.zip`` with commit-message metadata.
        Implementation lands in S4."""
        raise NotImplementedError("AzBlobBackend.put_zip_archive — S4")

    def delete_blob(self, blob_name: str) -> None:
        """Delete an absolute blob name. Implementation lands in S4."""
        raise NotImplementedError("AzBlobBackend.delete_blob — S4")

    # --- ref deletion -----------------------------------------------------

    def remove_remote_ref(self, remote_ref: str) -> str:
        """List+delete all bundle blobs under ``<prefix>/<remote_ref>/``.

        Returns a Git remote-helper response line: ``ok <ref>\\n`` on success,
        ``error <ref> not found\\n`` if absent, or
        ``error <ref> "multiple bundles..."`` if the layout is broken.
        Implementation lands in S4."""
        raise NotImplementedError("AzBlobBackend.remove_remote_ref — S4")

    # --- protected refs ---------------------------------------------------

    def is_protected(self, remote_ref: str) -> bool:
        """True if ``<prefix>/<remote_ref>/PROTECTED#`` exists.
        Implementation lands in S4."""
        raise NotImplementedError("AzBlobBackend.is_protected — S4")

    # --- HEAD -------------------------------------------------------------

    def get_remote_head(self) -> str:
        """Read ``<prefix>/HEAD`` as UTF-8. Implementation lands in S4."""
        raise NotImplementedError("AzBlobBackend.get_remote_head — S4")

    def init_remote_head(self, ref: str) -> None:
        """If ``<prefix>/HEAD`` does not exist, create it pointing at ``ref``.
        Implementation lands in S4."""
        raise NotImplementedError("AzBlobBackend.init_remote_head — S4")

    # --- per-ref locking --------------------------------------------------

    def acquire_lock(self, remote_ref: str) -> Optional[str]:
        """Conditional-create ``<prefix>/<remote_ref>/LOCK#.lock`` using
        Azure's If-None-Match: * (via ``overwrite=False``). On contention,
        check for staleness (``last_modified`` older than ``lock_ttl_seconds``)
        and reacquire if stale. Returns the lock blob name on success, or
        ``None`` on unrecoverable contention. Implementation lands in S4."""
        raise NotImplementedError("AzBlobBackend.acquire_lock — S4")

    def release_lock(self, remote_ref: str, lock_key: str) -> None:
        """Delete a previously-acquired lock. Idempotent (404 is fine).
        Implementation lands in S4."""
        raise NotImplementedError("AzBlobBackend.release_lock — S4")
