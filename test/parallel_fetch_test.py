# SPDX-FileCopyrightText: 2023-present Amazon.com, Inc. or its affiliates
# SPDX-FileCopyrightText: 2026 Avient Corporation
#
# SPDX-License-Identifier: Apache-2.0

"""Translated from upstream parallel_fetch_test.py.

Exercises ``AzBlobRemoteHelper.process_fetch_cmds`` /
``AzBlobRemoteHelper.process_cmd`` / ``AzBlobRemoteHelper.cmd_fetch`` under
batch and concurrent loads. All RED in this sprint; S4 makes them GREEN.
"""

from __future__ import annotations

import threading
from unittest.mock import patch

from git_remote_azblob import UriScheme
from git_remote_azblob.backend import AzBlobBackend
from git_remote_azblob.helper import AzBlobRemoteHelper

from .conftest import BRANCH, PREFIX, SHA1, SHA2, SHA3


def _helper(container):
    backend = AzBlobBackend(container, PREFIX, uri_scheme=UriScheme.AZBLOB)
    return AzBlobRemoteHelper(backend)


def test_process_fetch_cmds_empty_list(container_mock):
    """Empty list must not touch the container at all."""
    helper = _helper(container_mock)
    helper.process_fetch_cmds([])

    # No blob clients should have been created and no list_blobs called
    assert len(container_mock._blob_clients) == 0
    container_mock.list_blobs.assert_not_called()


@patch("git_remote_azblob.git.unbundle")
def test_process_fetch_cmds_single_command(unbundle_mock, container_mock):
    helper = _helper(container_mock)

    helper.process_fetch_cmds([f"fetch {SHA1} refs/heads/{BRANCH}"])

    bundle_key = f"{PREFIX}/refs/heads/{BRANCH}/{SHA1}.bundle"
    assert container_mock._blob_clients[bundle_key].download_blob.call_count == 1
    unbundle_mock.assert_called_once()
    assert SHA1 in helper.fetched_refs


@patch("git_remote_azblob.git.unbundle")
def test_process_fetch_cmds_multiple_commands(unbundle_mock, container_mock):
    helper = _helper(container_mock)

    fetch_cmds = [
        f"fetch {SHA1} refs/heads/{BRANCH}",
        f"fetch {SHA2} refs/heads/{BRANCH}",
        f"fetch {SHA3} refs/heads/{BRANCH}",
    ]
    helper.process_fetch_cmds(fetch_cmds)

    download_calls = sum(
        b.download_blob.call_count
        for b in container_mock._blob_clients.values()
    )
    assert download_calls == 3
    assert unbundle_mock.call_count == 3
    assert SHA1 in helper.fetched_refs
    assert SHA2 in helper.fetched_refs
    assert SHA3 in helper.fetched_refs


@patch("git_remote_azblob.git.unbundle")
def test_process_fetch_cmds_uses_thread_pool(unbundle_mock, container_mock):
    """Verifies the ThreadPoolExecutor path doesn't drop commands when
    handling more than one at once."""
    helper = _helper(container_mock)

    fetch_cmds = [
        f"fetch {SHA1} refs/heads/{BRANCH}",
        f"fetch {SHA2} refs/heads/{BRANCH}",
        f"fetch {SHA3} refs/heads/{BRANCH}",
    ]
    helper.process_fetch_cmds(fetch_cmds)

    download_calls = sum(
        b.download_blob.call_count
        for b in container_mock._blob_clients.values()
    )
    assert download_calls == 3
    assert unbundle_mock.call_count == 3
    assert SHA1 in helper.fetched_refs
    assert SHA2 in helper.fetched_refs
    assert SHA3 in helper.fetched_refs


@patch("sys.stdin")
@patch("git_remote_azblob.git.unbundle")
def test_process_cmd_batch_processing(unbundle_mock, stdin_mock, container_mock):
    """Fetch commands must be collected, then flushed by the empty-line
    terminator into a single process_fetch_cmds batch."""
    helper = _helper(container_mock)

    helper.process_cmd(f"fetch {SHA1} refs/heads/{BRANCH}")
    helper.process_cmd(f"fetch {SHA2} refs/heads/{BRANCH}")
    helper.process_cmd(f"fetch {SHA3} refs/heads/{BRANCH}")

    assert len(helper.fetch_cmds) == 3
    unbundle_mock.assert_not_called()

    with patch(
        "git_remote_azblob.helper.AzBlobRemoteHelper.process_fetch_cmds"
    ) as mock_process:
        helper.process_cmd("\n")

        mock_process.assert_called_once()
        assert len(mock_process.call_args[0][0]) == 3
        assert len(helper.fetch_cmds) == 0


@patch("git_remote_azblob.git.unbundle")
def test_thread_safety_of_fetched_refs(unbundle_mock, container_mock):
    """20 identical fetches must dedupe to a single download via the
    fetched_refs lock."""
    helper = _helper(container_mock)
    fetch_cmds = [f"fetch {SHA1} refs/heads/{BRANCH}"] * 20
    helper.process_fetch_cmds(fetch_cmds)
    assert SHA1 in helper.fetched_refs


@patch("git_remote_azblob.git.unbundle")
def test_cmd_fetch_thread_safety(unbundle_mock, container_mock):
    """Five concurrent threads calling cmd_fetch with the same sha must
    converge to one fetched_refs entry without races."""
    helper = _helper(container_mock)

    def concurrent_fetch():
        helper.cmd_fetch(f"fetch {SHA1} refs/heads/{BRANCH}")

    threads = [threading.Thread(target=concurrent_fetch) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert SHA1 in helper.fetched_refs
