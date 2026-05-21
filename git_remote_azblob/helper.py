# SPDX-FileCopyrightText: 2023-present Amazon.com, Inc. or its affiliates
# SPDX-FileCopyrightText: 2026 Avient Corporation
#
# SPDX-License-Identifier: Apache-2.0

"""Git remote helper for Azure Blob Storage.

This module is the stdin/stdout protocol shim that Git invokes when it
encounters an ``azblob://`` or ``azblob+zip://`` remote URL. Once implemented
in Sprint 4, it will translate Git's ``list`` / ``fetch`` / ``push`` /
``option`` commands into calls against ``git_remote_azblob.backend``.

Currently a stub. Implementation lands in S4.
"""

import sys


def main() -> None:
    sys.stderr.write(
        "git-remote-azblob: not yet implemented "
        "(scheduled for sprint S4 of the git-remote-azblob project).\n"
    )
    sys.exit(1)
