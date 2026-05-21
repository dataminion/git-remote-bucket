# SPDX-FileCopyrightText: 2023-present Amazon.com, Inc. or its affiliates
# SPDX-FileCopyrightText: 2026 Avient Corporation
#
# SPDX-License-Identifier: Apache-2.0

"""Management CLI for Azure Blob git remotes.

Provides ``git-azblob doctor``, ``protect``, ``unprotect``, ``delete-branch``.

All methods are stubs in this sprint (S3); implementation lands in S5.
"""

from __future__ import annotations

import sys
from typing import Any

from .backend import DEFAULT_LOCK_TTL_SECONDS


class Doctor:
    """Analyzes and repairs an Azure Blob git remote.

    Operates directly on a ``ContainerClient`` (not through ``AzBlobBackend``)
    because the doctor's job is precisely to inspect and surgically modify
    the storage layout when the normal invariants have been violated.

    All methods are stubs in this sprint; implementation lands in S5.
    """

    def __init__(
        self,
        container_client,
        prefix: str,
        delete_bundle: bool = False,
        lock_ttl_seconds: int = DEFAULT_LOCK_TTL_SECONDS,
        delete_stale_locks: bool = False,
    ) -> None:
        self.container = container_client
        self.prefix = prefix
        self.delete_bundle = delete_bundle
        self.lock_ttl_seconds = lock_ttl_seconds
        self.delete_stale_locks = delete_stale_locks

    def run(self) -> None:
        """End-to-end doctor flow: analyze_repo, print report, fix_issues.
        Implementation lands in S5."""
        raise NotImplementedError("Doctor.run — S5")

    def analyze_repo(self) -> dict[str, Any]:
        """Walk the prefix, returning a nested dict::

            {
                "<repo>": {
                    "refs": {
                        "<ref>": {"protected": bool, "bundles": [{sha, lastModified}, ...]}
                    },
                    "HEAD": "<ref>" | "Missing"
                }
            }

        Implementation lands in S5."""
        raise NotImplementedError("Doctor.analyze_repo — S5")

    def fix_issues(self, repos: dict[str, Any]) -> None:
        """Dispatch to ``fix_multiple_bundles``, ``fix_head``, and
        ``list_and_handle_stale_locks`` based on the analysis.
        Implementation lands in S5."""
        raise NotImplementedError("Doctor.fix_issues — S5")

    def fix_multiple_bundles(
        self, repos: dict[str, Any], repo: str, ref: str
    ) -> None:
        """Interactive recovery when a ref has more than one bundle.

        Either deletes the extras (``--delete-bundle``) or moves them to
        new branches named ``<ref>_<random8>``. Uses ``input()`` to ask
        which bundle to keep. Implementation lands in S5."""
        raise NotImplementedError("Doctor.fix_multiple_bundles — S5")

    def fix_head(self, repos: dict[str, Any], repo: str) -> None:
        """Interactive recovery when HEAD is missing or points at a
        non-existent ref. Asks the user which existing head to set as
        the new HEAD. Implementation lands in S5."""
        raise NotImplementedError("Doctor.fix_head — S5")

    def list_and_handle_stale_locks(self) -> list[tuple[str, int]]:
        """Scan the prefix for ``.lock`` blobs older than
        ``self.lock_ttl_seconds``. Returns the list of (key, age_seconds);
        deletes them when ``self.delete_stale_locks`` is True.
        Implementation lands in S5."""
        raise NotImplementedError("Doctor.list_and_handle_stale_locks — S5")


class ManageBranch:
    """Manages a single named branch on the remote.

    Used by the ``delete-branch``, ``protect``, and ``unprotect`` subcommands.

    All methods are stubs in this sprint; implementation lands in S5.
    """

    def __init__(self, container_client, prefix: str, branch: str) -> None:
        self.container = container_client
        self.prefix = prefix
        self.branch = branch
        if not self.get_branch_content():
            raise ValueError(f"Branch {self.branch} does not exist")

    def process_cmd(self, cmd: str) -> None:
        """Dispatch to ``delete_branch`` / ``protect_branch`` / ``unprotect_branch``."""
        raise NotImplementedError("ManageBranch.process_cmd — S5")

    def get_branch_content(self) -> list:
        """List all blobs under ``<prefix>/refs/heads/<branch>/``.
        Implementation lands in S5."""
        raise NotImplementedError("ManageBranch.get_branch_content — S5")

    def delete_branch(self) -> None:
        """Interactive (y/N) deletion of all blobs under the branch prefix.
        Implementation lands in S5."""
        raise NotImplementedError("ManageBranch.delete_branch — S5")

    def protect_branch(self) -> None:
        """Create the ``<prefix>/refs/heads/<branch>/PROTECTED#`` sentinel.
        Implementation lands in S5."""
        raise NotImplementedError("ManageBranch.protect_branch — S5")

    def unprotect_branch(self) -> None:
        """Delete the ``<prefix>/refs/heads/<branch>/PROTECTED#`` sentinel.
        Implementation lands in S5."""
        raise NotImplementedError("ManageBranch.unprotect_branch — S5")


def main() -> None:
    """Console-script entry point for ``git-azblob``.

    Subcommands: ``doctor`` / ``protect`` / ``unprotect`` / ``delete-branch``.
    Implementation lands in S5."""
    sys.stderr.write(
        "git-azblob: not yet implemented "
        "(scheduled for sprint S5 of the git-remote-azblob project).\n"
    )
    sys.exit(1)
