# SPDX-FileCopyrightText: 2023-present Amazon.com, Inc. or its affiliates
# SPDX-FileCopyrightText: 2026 Avient Corporation
#
# SPDX-License-Identifier: Apache-2.0

"""Git LFS custom transfer for Azure Blob Storage.

Implements git-lfs's `custom transfer agent`_ protocol against an Azure Blob
container. Reads JSON event lines on stdin, writes JSON event lines on
stdout. Each LFS object (oid) is stored at ``<prefix>/lfs/<oid>`` in the
container.

All methods are stubs in this sprint (S3); implementation lands in S5.

.. _custom transfer agent:
   https://github.com/git-lfs/git-lfs/blob/main/docs/custom-transfers.md
"""

from __future__ import annotations

import sys
import threading
from typing import Any

# Imported here so S3 tests can patch ``git_remote_azblob.lfs.build_container_client``
# even before S5 wires up the actual call sites. The name is re-exported as a
# module attribute. noqa pacifies the lint warning until S5 uses it.
from ._client import build_container_client  # noqa: F401


class ProgressHook:
    """Adapter from ``azure-storage-blob``'s ``progress_hook(current, total)``
    callback signature to the LFS protocol's per-oid ``progress`` events.

    LFS expects events like::

        {"event": "progress", "oid": "<oid>", "bytesSoFar": N, "bytesSinceLast": M}

    Azure's progress callback fires with ``(current_bytes, total_bytes)``;
    we compute ``bytesSinceLast`` by tracking ``current`` between calls.

    Implementation lands in S5.
    """

    def __init__(self, oid: str) -> None:
        self.oid = oid
        self._seen_so_far = 0
        self._lock = threading.Lock()

    def __call__(self, current: int, total: int | None = None) -> None:
        raise NotImplementedError("ProgressHook.__call__ — S5")


def write_error_event(*, oid: str, error: str, flush: bool = False) -> None:
    """Emit an LFS ``complete`` event with an error block on stdout.
    Implementation lands in S5."""
    raise NotImplementedError("write_error_event — S5")


class LFSProcess:
    """Per-session LFS transfer state.

    A new instance is created when LFS sends an ``init`` event; it parses
    the remote URI, lazily resolves a ``ContainerClient``, and handles
    subsequent ``upload`` / ``download`` events.

    All methods are stubs in this sprint; implementation lands in S5.
    """

    def __init__(self, azblob_uri: str) -> None:
        self.azblob_uri = azblob_uri
        self.container_client = None  # lazily initialised by ensure_container
        self.container: str | None = None
        self.prefix: str | None = None

    def ensure_container(self) -> None:
        """Construct the ``ContainerClient`` on first use using
        ``build_container_client(self.container)``. No-op on subsequent calls.
        Implementation lands in S5."""
        raise NotImplementedError("LFSProcess.ensure_container — S5")

    def upload(self, event: dict[str, Any]) -> None:
        """Handle a single LFS ``upload`` event. Reads the file at
        ``event["path"]`` and uploads it to ``<prefix>/lfs/<oid>``. Idempotent:
        if a blob with the same OID already exists, completes without
        re-uploading. Emits progress events during transfer.
        Implementation lands in S5."""
        raise NotImplementedError("LFSProcess.upload — S5")

    def download(self, event: dict[str, Any]) -> None:
        """Handle a single LFS ``download`` event. Downloads
        ``<prefix>/lfs/<oid>`` into the local LFS temp directory and emits a
        ``complete`` event with the local ``path``. Implementation lands in S5."""
        raise NotImplementedError("LFSProcess.download — S5")


def install() -> None:
    """Register this binary as git-lfs's standalone transfer agent for the
    current repository. Implementation lands in S5."""
    raise NotImplementedError("install — S5")


def main() -> None:
    """Console-script entry point for ``git-lfs-azblob``.

    Subcommands:
        ``install``          register as the LFS custom transfer
        ``enable-debug``     turn on debug logging in git config
        ``disable-debug``    turn off debug logging
        (no args)            run the event loop (called by git-lfs)

    Implementation lands in S5."""
    sys.stderr.write(
        "git-lfs-azblob: not yet implemented "
        "(scheduled for sprint S5 of the git-remote-azblob project).\n"
    )
    sys.exit(1)
