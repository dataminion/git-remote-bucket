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
"""

from __future__ import annotations

import datetime
import logging
from typing import Optional

from azure.core.exceptions import (
    HttpResponseError,
    ResourceExistsError,
    ResourceNotFoundError,
)

from .enums import UriScheme

DEFAULT_LOCK_TTL_SECONDS = 60

logger = logging.getLogger(__name__)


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
        newest first."""
        blobs = list(self.container.list_blobs(name_starts_with=self.prefix))
        blobs.sort(key=lambda b: b.last_modified, reverse=True)
        prefix_with_slash = self.prefix + "/"
        return [
            b.name.removeprefix(prefix_with_slash)
            for b in blobs
            if b.name.startswith(self.prefix + "/refs")
            and b.name.endswith(".bundle")
        ]

    def get_bundles_for_ref(self, remote_ref: str) -> list:
        """List bundle blobs under ``<prefix>/<remote_ref>/``, excluding
        ``PROTECTED#`` sentinels, ``.zip`` archives, and ``.lock`` files."""
        prefix = f"{self.prefix}/{remote_ref}/"
        return [
            b
            for b in self.container.list_blobs(name_starts_with=prefix)
            if "PROTECTED#" not in b.name
            and ".zip" not in b.name
            and "/LOCKS/" not in b.name
            and not b.name.endswith(".lock")
        ]

    # --- bundle I/O -------------------------------------------------------

    def get_bundle(self, remote_ref: str, sha: str, output_path: str) -> None:
        """Download ``<prefix>/<remote_ref>/<sha>.bundle`` to ``output_path``
        using multipart concurrency (the Azure SDK equivalent of boto3's
        ``TransferConfig`` is the ``max_concurrency`` argument)."""
        blob_name = f"{self.prefix}/{remote_ref}/{sha}.bundle"
        blob_client = self.container.get_blob_client(blob_name)
        downloader = blob_client.download_blob(max_concurrency=8)
        with open(output_path, "wb") as f:
            downloader.readinto(f)

    def put_bundle(self, remote_ref: str, sha: str, source_path: str) -> None:
        """Upload ``source_path`` to ``<prefix>/<remote_ref>/<sha>.bundle``."""
        blob_name = f"{self.prefix}/{remote_ref}/{sha}.bundle"
        blob_client = self.container.get_blob_client(blob_name)
        with open(source_path, "rb") as f:
            blob_client.upload_blob(f, overwrite=True, max_concurrency=8)

    def put_zip_archive(
        self, remote_ref: str, sha: str, source_path: str, commit_msg: str
    ) -> None:
        """For ``AZBLOB_ZIP`` scheme: upload ``source_path`` as
        ``<prefix>/<remote_ref>/repo.zip`` with commit-message metadata."""
        blob_name = f"{self.prefix}/{remote_ref}/repo.zip"
        blob_client = self.container.get_blob_client(blob_name)
        with open(source_path, "rb") as f:
            blob_client.upload_blob(
                f,
                overwrite=True,
                max_concurrency=8,
                metadata={"codepipeline-artifact-revision-summary": commit_msg},
                content_settings=None,
            )

    def delete_blob(self, blob_name: str) -> None:
        """Delete an absolute blob name (e.g., ``<prefix>/refs/heads/main/<sha>.bundle``).
        Idempotent: a 404 is logged but not raised."""
        blob_client = self.container.get_blob_client(blob_name)
        try:
            blob_client.delete_blob()
        except ResourceNotFoundError:
            logger.info(f"delete_blob: {blob_name} already absent")

    # --- ref deletion -----------------------------------------------------

    def remove_remote_ref(self, remote_ref: str) -> str:
        """List+delete all blobs under ``<prefix>/<remote_ref>/``.

        Returns a Git remote-helper response line.
        """
        logger.info(f"Removing remote ref {remote_ref}")
        prefix = f"{self.prefix}/{remote_ref}/"
        objs = list(self.container.list_blobs(name_starts_with=prefix))
        if not objs:
            return f"error {remote_ref} not found\n"

        # The expected counts: 1 bundle for AZBLOB, bundle + repo.zip for AZBLOB_ZIP
        expected = 1 if self.uri_scheme == UriScheme.AZBLOB else 2
        if len(objs) != expected:
            return (
                f'error {remote_ref} "multiple bundles exists on server. '
                f'Run git-azblob doctor to fix."?\n'
            )

        for obj in objs:
            self.delete_blob(obj.name)
        return f"ok {remote_ref}\n"

    # --- protected refs ---------------------------------------------------

    def is_protected(self, remote_ref: str) -> bool:
        """True if ``<prefix>/<remote_ref>/PROTECTED#`` exists."""
        sentinel_prefix = f"{self.prefix}/{remote_ref}/PROTECTED#"
        for _ in self.container.list_blobs(name_starts_with=sentinel_prefix):
            return True
        return False

    # --- HEAD -------------------------------------------------------------

    def get_remote_head(self) -> str:
        """Read ``<prefix>/HEAD`` as UTF-8."""
        head_blob = self.container.get_blob_client(f"{self.prefix}/HEAD")
        return head_blob.download_blob().readall().decode("utf-8").strip()

    def init_remote_head(self, ref: str) -> None:
        """If ``<prefix>/HEAD`` does not exist, create it pointing at ``ref``."""
        head_blob = self.container.get_blob_client(f"{self.prefix}/HEAD")
        try:
            head_blob.get_blob_properties()
        except ResourceNotFoundError:
            head_blob.upload_blob(ref.encode("utf-8"), overwrite=True)

    # --- per-ref locking --------------------------------------------------

    def acquire_lock(self, remote_ref: str) -> Optional[str]:
        """Conditional-create ``<prefix>/<remote_ref>/LOCK#.lock``.

        Uses Azure's ``If-None-Match: *`` semantics (via ``overwrite=False``).
        On contention, check for staleness and reacquire if older than
        ``self.lock_ttl_seconds``. Returns the lock blob name on success,
        or ``None`` on unrecoverable contention.
        """
        lock_key = f"{self.prefix}/{remote_ref}/LOCK#.lock"
        blob_client = self.container.get_blob_client(lock_key)
        try:
            blob_client.upload_blob(b"", overwrite=False)
            return lock_key
        except ResourceExistsError:
            # Check staleness
            try:
                props = blob_client.get_blob_properties()
                last_modified = props.last_modified
                if last_modified is not None:
                    now = datetime.datetime.now(tz=last_modified.tzinfo)
                    age = (now - last_modified).total_seconds()
                    if age > self.lock_ttl_seconds:
                        blob_client.delete_blob()
                        blob_client.upload_blob(b"", overwrite=False)
                        return lock_key
            except (ResourceNotFoundError, ResourceExistsError, HttpResponseError) as e:
                logger.info(
                    f"failed to check staleness of {lock_key} for {remote_ref}: {e}"
                )
            return None

    def release_lock(self, remote_ref: str, lock_key: str) -> None:
        """Delete a previously-acquired lock. Idempotent (404 is fine)."""
        blob_client = self.container.get_blob_client(lock_key)
        try:
            blob_client.delete_blob()
        except ResourceNotFoundError:
            logger.info(f"lock {lock_key} already released")
