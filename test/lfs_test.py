# SPDX-FileCopyrightText: 2026 Avient Corporation
#
# SPDX-License-Identifier: Apache-2.0

"""Tests for git_remote_azblob.lfs — the Git LFS custom transfer.

NEW spec — the upstream project shipped lfs.py with zero tests. These tests
define what the Azure version should do; S5 implements them.

LFS custom-transfer protocol summary:
- Each event is one line of JSON on stdin.
- Responses are one line of JSON on stdout.
- ``init`` event sets up the session (we parse the remote URL here).
- ``upload`` event: read file at event["path"], upload to blob
  ``<prefix>/lfs/<oid>``, emit ``progress`` events, then ``complete``.
- ``download`` event: download ``<prefix>/lfs/<oid>`` to local LFS tmp,
  emit ``progress`` events, then ``complete`` with a ``path`` field.
- Errors are ``complete`` events with an ``error`` block.
"""

from __future__ import annotations

import json
from io import StringIO
from unittest.mock import MagicMock, patch

import pytest
from azure.core.exceptions import HttpResponseError

from git_remote_azblob.lfs import (
    LFSProcess,
    ProgressHook,
    install,
    main,
    write_error_event,
)

from .conftest import PREFIX, SHA1


OID = "abc123def456"
LFS_BLOB_KEY = f"{PREFIX}/lfs/{OID}"
VALID_URI = f"azblob://test-container/{PREFIX}"


# ---------------------------------------------------------------------------
# URI parsing in __init__
# ---------------------------------------------------------------------------


@patch("sys.stdout", new_callable=StringIO)
def test_lfs_process_parses_valid_uri(stdout_mock):
    """A valid azblob:// URI must populate container + prefix and ack on stdout."""
    lfs = LFSProcess(VALID_URI)

    assert lfs.container == "test-container"
    assert lfs.prefix == PREFIX
    # LFS protocol: ack the init event with an empty JSON object
    assert stdout_mock.getvalue().strip().endswith("{}")


@patch("sys.stdout", new_callable=StringIO)
def test_lfs_process_invalid_uri_emits_error(stdout_mock):
    """An invalid URI must emit an error event, not raise."""
    LFSProcess("not-a-valid-uri")

    output = stdout_mock.getvalue()
    assert "error" in output.lower()


# ---------------------------------------------------------------------------
# ProgressHook
# ---------------------------------------------------------------------------


@patch("sys.stdout", new_callable=StringIO)
def test_progress_hook_emits_progress_event(stdout_mock):
    """Each call emits a ``progress`` JSON event with bytesSoFar and bytesSinceLast."""
    hook = ProgressHook(OID)
    hook(1024, 8192)

    line = stdout_mock.getvalue().strip()
    payload = json.loads(line)
    assert payload["event"] == "progress"
    assert payload["oid"] == OID
    assert payload["bytesSoFar"] == 1024
    assert payload["bytesSinceLast"] == 1024


@patch("sys.stdout", new_callable=StringIO)
def test_progress_hook_tracks_delta_between_calls(stdout_mock):
    """Second call's bytesSinceLast must be (current - previous), not just current."""
    hook = ProgressHook(OID)
    hook(1024, 8192)
    hook(3072, 8192)  # delta = 2048

    lines = stdout_mock.getvalue().strip().split("\n")
    second = json.loads(lines[1])
    assert second["bytesSoFar"] == 3072
    assert second["bytesSinceLast"] == 2048


# ---------------------------------------------------------------------------
# write_error_event
# ---------------------------------------------------------------------------


@patch("sys.stdout", new_callable=StringIO)
def test_write_error_event(stdout_mock):
    write_error_event(oid=OID, error="something went wrong")

    payload = json.loads(stdout_mock.getvalue().strip())
    assert payload["event"] == "complete"
    assert payload["oid"] == OID
    assert payload["error"]["code"] == 2
    assert payload["error"]["message"] == "something went wrong"


# ---------------------------------------------------------------------------
# Upload
# ---------------------------------------------------------------------------


@patch("git_remote_azblob.lfs.build_container_client")
@patch("sys.stdout", new_callable=StringIO)
def test_upload_uploads_and_emits_complete(
    stdout_mock, build_cc_mock, container_mock, tmp_path
):
    """Happy path: file is uploaded to <prefix>/lfs/<oid> and a complete event is emitted."""
    build_cc_mock.return_value = container_mock
    container_mock.list_blobs.return_value = iter([])

    # Real file on disk so the upload's open() succeeds
    src = tmp_path / "lfs-payload"
    src.write_bytes(b"fake-lfs-payload")

    lfs = LFSProcess(VALID_URI)
    lfs.upload({"event": "upload", "oid": OID, "path": str(src)})

    blob = container_mock._blob_clients[LFS_BLOB_KEY]
    assert blob.upload_blob.call_count == 1

    last_line = stdout_mock.getvalue().strip().split("\n")[-1]
    payload = json.loads(last_line)
    assert payload["event"] == "complete"
    assert payload["oid"] == OID
    assert "error" not in payload


@patch("git_remote_azblob.lfs.build_container_client")
@patch("sys.stdout", new_callable=StringIO)
def test_upload_short_circuits_when_oid_exists(
    stdout_mock, build_cc_mock, container_mock
):
    """Idempotency: if a blob with the same oid already exists, skip upload.

    Note: the short-circuit happens BEFORE any get_blob_client call, so the
    assertion looks at total upload_blob calls across all blob clients
    (which should be zero), not at a specific blob client (which won't exist)."""
    build_cc_mock.return_value = container_mock
    existing = MagicMock()
    existing.name = LFS_BLOB_KEY
    container_mock.list_blobs.return_value = iter([existing])

    lfs = LFSProcess(VALID_URI)
    lfs.upload({"event": "upload", "oid": OID, "path": "/tmp/fake-lfs-file"})

    total_uploads = sum(
        b.upload_blob.call_count for b in container_mock._blob_clients.values()
    )
    assert total_uploads == 0

    last_line = stdout_mock.getvalue().strip().split("\n")[-1]
    payload = json.loads(last_line)
    assert payload["event"] == "complete"
    assert payload["oid"] == OID


@patch("git_remote_azblob.lfs.build_container_client")
@patch("sys.stdout", new_callable=StringIO)
def test_upload_error_emits_error_event(
    stdout_mock, build_cc_mock, container_mock
):
    """Azure SDK errors during upload must surface as LFS error events,
    not raise."""
    build_cc_mock.return_value = container_mock
    container_mock.list_blobs.return_value = iter([])
    blob = container_mock.get_blob_client(LFS_BLOB_KEY)
    blob.upload_blob.side_effect = HttpResponseError(
        message="server error", response=MagicMock(status_code=500)
    )

    lfs = LFSProcess(VALID_URI)
    lfs.upload({"event": "upload", "oid": OID, "path": "/tmp/fake-lfs-file"})

    last_line = stdout_mock.getvalue().strip().split("\n")[-1]
    payload = json.loads(last_line)
    assert payload["event"] == "complete"
    assert payload["oid"] == OID
    assert "error" in payload


# ---------------------------------------------------------------------------
# Download
# ---------------------------------------------------------------------------


@patch("git_remote_azblob.lfs.build_container_client")
@patch("sys.stdout", new_callable=StringIO)
def test_download_downloads_and_emits_complete(
    stdout_mock, build_cc_mock, container_mock, tmp_path
):
    """Download writes the blob to the local LFS tmp path and emits a complete
    event with the path."""
    build_cc_mock.return_value = container_mock

    lfs = LFSProcess(VALID_URI)
    lfs.download({"event": "download", "oid": OID})

    blob = container_mock._blob_clients[LFS_BLOB_KEY]
    assert blob.download_blob.call_count == 1

    last_line = stdout_mock.getvalue().strip().split("\n")[-1]
    payload = json.loads(last_line)
    assert payload["event"] == "complete"
    assert payload["oid"] == OID
    assert "path" in payload


@patch("git_remote_azblob.lfs.build_container_client")
@patch("sys.stdout", new_callable=StringIO)
def test_download_error_emits_error_event(
    stdout_mock, build_cc_mock, container_mock
):
    build_cc_mock.return_value = container_mock
    blob = container_mock.get_blob_client(LFS_BLOB_KEY)
    blob.download_blob.side_effect = HttpResponseError(
        message="server error", response=MagicMock(status_code=500)
    )

    lfs = LFSProcess(VALID_URI)
    lfs.download({"event": "download", "oid": OID})

    last_line = stdout_mock.getvalue().strip().split("\n")[-1]
    payload = json.loads(last_line)
    assert payload["event"] == "complete"
    assert payload["oid"] == OID
    assert "error" in payload


# ---------------------------------------------------------------------------
# install() and main() event loop
# ---------------------------------------------------------------------------


@patch("subprocess.run")
def test_install_configures_git_lfs(subprocess_run_mock):
    """``git-lfs-azblob install`` must register the custom transfer with git config."""
    subprocess_run_mock.return_value = MagicMock(returncode=0, stderr=b"")
    install()

    calls = [
        " ".join(call.args[0]) if call.args else ""
        for call in subprocess_run_mock.call_args_list
    ]
    # Two config entries: the path and the standalone-transfer-agent
    assert any(
        "lfs.customtransfer.git-lfs-azblob.path" in c and "git-lfs-azblob" in c
        for c in calls
    )
    assert any("lfs.standalonetransferagent" in c for c in calls)


@patch("git_remote_azblob.lfs.LFSProcess")
@patch("subprocess.run")
@patch("sys.stdin")
def test_main_dispatches_init_then_upload(
    stdin_mock, subprocess_run_mock, lfs_process_cls_mock
):
    """The main event loop must:
    - On ``init``: resolve the remote URL via ``git remote get-url``,
      instantiate LFSProcess.
    - On ``upload``: dispatch to LFSProcess.upload.
    - On ``download``: dispatch to LFSProcess.download.
    """
    subprocess_run_mock.return_value = MagicMock(
        returncode=0,
        stdout=VALID_URI.encode(),
        stderr=b"",
    )
    events = [
        json.dumps({"event": "init", "remote": "origin"}) + "\n",
        json.dumps({"event": "upload", "oid": OID, "path": "/tmp/x"}) + "\n",
        json.dumps({"event": "download", "oid": OID}) + "\n",
        "",  # EOF terminates the loop
    ]
    stdin_mock.readline.side_effect = events

    # Run main (no args = event-loop mode)
    with patch("sys.argv", ["git-lfs-azblob"]):
        try:
            main()
        except SystemExit:
            pass

    lfs_instance = lfs_process_cls_mock.return_value
    lfs_process_cls_mock.assert_called_once_with(azblob_uri=VALID_URI)
    lfs_instance.upload.assert_called_once()
    lfs_instance.download.assert_called_once()
