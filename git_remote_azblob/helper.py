# SPDX-FileCopyrightText: 2023-present Amazon.com, Inc. or its affiliates
# SPDX-FileCopyrightText: 2026 Avient Corporation
#
# SPDX-License-Identifier: Apache-2.0

"""Git remote helper for Azure Blob Storage.

Stdin/stdout protocol shim. Git invokes this when it encounters an
``azblob://`` or ``azblob+zip://`` remote URL. The class translates Git's
``list`` / ``fetch`` / ``push`` / ``option`` commands into calls against
``AzBlobBackend``.

All methods are stubs in this sprint; implementation lands in S4.
"""

import sys
from threading import Lock

from .backend import AzBlobBackend


class Mode:
    FETCH = "fetch"
    PUSH = "push"


class AzBlobRemoteHelper:
    """Git remote-helper protocol implementation backed by ``AzBlobBackend``."""

    def __init__(self, backend: AzBlobBackend) -> None:
        self.backend = backend
        self.mode: str | None = None
        self.fetched_refs: list[str] = []
        self.fetched_refs_lock = Lock()
        self.push_cmds: list[str] = []
        self.fetch_cmds: list[str] = []

    # --- protocol commands ------------------------------------------------

    def cmd_list(self, *, for_push: bool = False) -> None:
        """Emit ``list``/``list for-push`` response on stdout.
        Implementation lands in S4."""
        raise NotImplementedError("AzBlobRemoteHelper.cmd_list — S4")

    def cmd_fetch(self, args: str) -> None:
        """Handle one ``fetch <sha> <ref>`` request. Implementation lands in S4."""
        raise NotImplementedError("AzBlobRemoteHelper.cmd_fetch — S4")

    def cmd_push(self, args: str) -> str:
        """Handle one ``push [+]<local>:<remote>`` request. Returns the
        protocol response line. Implementation lands in S4."""
        raise NotImplementedError("AzBlobRemoteHelper.cmd_push — S4")

    def cmd_option(self, arg: str) -> None:
        """Handle ``option <name> <value>``. Implementation lands in S4."""
        raise NotImplementedError("AzBlobRemoteHelper.cmd_option — S4")

    def cmd_capabilities(self) -> None:
        """Emit the helper's capability list on stdout. Implementation lands in S4."""
        raise NotImplementedError("AzBlobRemoteHelper.cmd_capabilities — S4")

    # --- batch processing -------------------------------------------------

    def process_fetch_cmds(self, cmds: list[str]) -> None:
        """Run a batch of fetch commands in parallel. Implementation lands in S4."""
        raise NotImplementedError("AzBlobRemoteHelper.process_fetch_cmds — S4")

    def process_cmd(self, cmd: str) -> None:
        """Dispatch one protocol command. Implementation lands in S4."""
        raise NotImplementedError("AzBlobRemoteHelper.process_cmd — S4")


def main() -> None:
    """Console-script entry point for ``git-remote-azblob`` /
    ``git-remote-azblob+zip``. Implementation lands in S4."""
    sys.stderr.write(
        "git-remote-azblob: not yet implemented "
        "(scheduled for sprint S4 of the git-remote-azblob project).\n"
    )
    sys.exit(1)
