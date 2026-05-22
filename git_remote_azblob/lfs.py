# SPDX-FileCopyrightText: 2023-present Amazon.com, Inc. or its affiliates
# SPDX-FileCopyrightText: 2026 Avient Corporation
#
# SPDX-License-Identifier: Apache-2.0

"""Git LFS custom transfer for Azure Blob Storage.

Implements git-lfs's `custom transfer agent`_ protocol against an Azure Blob
container. Reads JSON event lines on stdin, writes JSON event lines on
stdout. Each LFS object (oid) is stored at ``<prefix>/lfs/<oid>`` in the
container.

.. _custom transfer agent:
   https://github.com/git-lfs/git-lfs/blob/main/docs/custom-transfers.md
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import threading
from typing import Any

from ._client import build_container_client
from .common import parse_git_url
from .git import validate_ref_name

# LFS log file lives under .git/lfs/tmp/ to match git-lfs conventions
if "lfs" in __name__:
    try:
        os.makedirs(".git/lfs/tmp", exist_ok=True)
        logging.basicConfig(
            level=logging.ERROR,
            format="%(asctime)s - %(levelname)s - %(process)d - %(message)s",
            filename=".git/lfs/tmp/git-lfs-azblob.log",
        )
    except OSError:
        # Not inside a git repo (e.g., running tests) — log to stderr instead
        logging.basicConfig(
            level=logging.ERROR,
            format="%(asctime)s - %(levelname)s - %(message)s",
            stream=sys.stderr,
        )

logger = logging.getLogger(__name__)


class ProgressHook:
    """Adapter from ``azure-storage-blob``'s ``progress_hook(current, total)``
    callback signature to the LFS protocol's per-oid ``progress`` events.
    """

    def __init__(self, oid: str) -> None:
        self.oid = oid
        self._seen_so_far = 0
        self._lock = threading.Lock()

    def __call__(self, current: int, total: int | None = None) -> None:
        with self._lock:
            delta = current - self._seen_so_far
            self._seen_so_far = current
            event = {
                "event": "progress",
                "oid": self.oid,
                "bytesSoFar": current,
                "bytesSinceLast": delta,
            }
            sys.stdout.write(f"{json.dumps(event)}\n")
            sys.stdout.flush()


def write_error_event(*, oid: str, error: str, flush: bool = False) -> None:
    """Emit an LFS ``complete`` event with an error block on stdout."""
    event = {
        "event": "complete",
        "oid": oid,
        "error": {"code": 2, "message": error},
    }
    sys.stdout.write(f"{json.dumps(event)}\n")
    if flush:
        sys.stdout.flush()


class LFSProcess:
    """Per-session LFS transfer state.

    A new instance is created when LFS sends an ``init`` event; it parses
    the remote URI, lazily resolves a ``ContainerClient``, and handles
    subsequent ``upload`` / ``download`` events.
    """

    def __init__(self, azblob_uri: str) -> None:
        self.azblob_uri = azblob_uri
        self.container_client = None
        self.container: str | None = None
        self.prefix: str | None = None

        _scheme, container, prefix = parse_git_url(azblob_uri)
        if container is None or prefix is None:
            logger.error(f"azblob URI {azblob_uri} is invalid")
            err = {
                "error": {
                    "code": 32,
                    "message": f"azblob URI {azblob_uri} is invalid",
                }
            }
            sys.stdout.write(f"{json.dumps(err)}\n")
            sys.stdout.flush()
            return

        self.container = container
        self.prefix = prefix
        # ACK the init event with an empty object (LFS convention)
        sys.stdout.write("{}\n")
        sys.stdout.flush()

    def ensure_container(self) -> None:
        """Construct the ``ContainerClient`` on first use. No-op on subsequent
        calls."""
        if self.container_client is not None:
            return
        if self.container is None:
            return  # __init__ failed earlier
        self.container_client = build_container_client(self.container)

    def upload(self, event: dict[str, Any]) -> None:
        """Handle a single LFS ``upload`` event. Reads the file at
        ``event["path"]`` and uploads it to ``<prefix>/lfs/<oid>``. Idempotent:
        if a blob with the same OID already exists, completes without
        re-uploading. Emits progress events during transfer."""
        oid = event["oid"]
        logger.debug(f"upload {oid}")
        try:
            self.ensure_container()
            blob_name = f"{self.prefix}/lfs/{oid}"

            # Idempotency check: skip if the OID is already in storage
            existing = list(
                self.container_client.list_blobs(name_starts_with=blob_name)
            )
            if existing:
                logger.debug(f"lfs object {oid} already exists, skipping")
                sys.stdout.write(
                    f"{json.dumps({'event': 'complete', 'oid': oid})}\n"
                )
                sys.stdout.flush()
                return

            blob_client = self.container_client.get_blob_client(blob_name)
            with open(event["path"], "rb") as f:
                blob_client.upload_blob(
                    f,
                    overwrite=True,
                    max_concurrency=8,
                    progress_hook=ProgressHook(oid),
                )
            sys.stdout.write(
                f"{json.dumps({'event': 'complete', 'oid': oid})}\n"
            )
        except Exception as e:
            logger.error(e)
            write_error_event(oid=oid, error=str(e))
        sys.stdout.flush()

    def download(self, event: dict[str, Any]) -> None:
        """Handle a single LFS ``download`` event. Downloads
        ``<prefix>/lfs/<oid>`` into the local LFS temp directory and emits a
        ``complete`` event with the local ``path``."""
        oid = event["oid"]
        logger.debug(f"download {oid}")
        try:
            self.ensure_container()
            blob_name = f"{self.prefix}/lfs/{oid}"
            temp_dir = os.path.abspath(".git/lfs/tmp")
            os.makedirs(temp_dir, exist_ok=True)
            output_path = f"{temp_dir}/{oid}"

            blob_client = self.container_client.get_blob_client(blob_name)
            downloader = blob_client.download_blob(
                max_concurrency=8,
                progress_hook=ProgressHook(oid),
            )
            with open(output_path, "wb") as f:
                downloader.readinto(f)

            done = {"event": "complete", "oid": oid, "path": output_path}
            sys.stdout.write(f"{json.dumps(done)}\n")
        except Exception as e:
            logger.error(e)
            write_error_event(oid=oid, error=str(e))
        sys.stdout.flush()


def _resolve_self_path() -> str:
    """Find an absolute path to this binary.

    git-lfs spawns the custom transfer agent via the path stored in the
    repo's git config. Storing a bare name like ``git-lfs-azblob`` relies
    on git-lfs's spawning context having our binary on PATH — which it
    often doesn't (git config paths are not always evaluated against the
    shell PATH the user invoked git with). Storing an absolute path
    eliminates the failure mode where ``git reset --hard`` triggers a
    smudge that can't find our transfer.
    """
    resolved = shutil.which("git-lfs-azblob")
    if resolved:
        return resolved
    if sys.argv and os.path.sep in sys.argv[0]:
        return os.path.realpath(sys.argv[0])
    return "git-lfs-azblob"  # last resort — at least keeps install() working


def install() -> None:
    """Register this binary as git-lfs's standalone transfer agent for the
    current repository."""
    self_path = _resolve_self_path()
    result = subprocess.run(
        [
            "git",
            "config",
            "--add",
            "lfs.customtransfer.git-lfs-azblob.path",
            self_path,
        ],
        stderr=subprocess.PIPE,
    )
    if result.returncode != 0:
        sys.stderr.write(result.stderr.decode("utf-8").strip())
        sys.stderr.flush()
        sys.exit(1)
    result = subprocess.run(
        [
            "git",
            "config",
            "--add",
            "lfs.standalonetransferagent",
            "git-lfs-azblob",
        ],
        stderr=subprocess.PIPE,
    )
    if result.returncode != 0:
        sys.stderr.write(result.stderr.decode("utf-8").strip())
        sys.stderr.flush()
        sys.exit(1)

    sys.stdout.write("git-lfs-azblob installed\n")
    sys.stdout.flush()


def main() -> None:  # noqa: C901
    """Console-script entry point for ``git-lfs-azblob``."""
    if len(sys.argv) > 1:
        cmd = sys.argv[1]
        if cmd == "install":
            install()
            sys.exit(0)
        elif cmd == "debug":
            logger.setLevel(logging.DEBUG)
        elif cmd == "enable-debug":
            subprocess.run(
                [
                    "git",
                    "config",
                    "--add",
                    "lfs.customtransfer.git-lfs-azblob.args",
                    "debug",
                ]
            )
            print("debug enabled")
            sys.exit(0)
        elif cmd == "disable-debug":
            subprocess.run(
                [
                    "git",
                    "config",
                    "--unset",
                    "lfs.customtransfer.git-lfs-azblob.args",
                ]
            )
            print("debug disabled")
            sys.exit(0)
        else:
            print(f"unknown command {cmd}")
            sys.exit(1)

    lfs_process: LFSProcess | None = None
    while True:
        logger.debug("git-lfs-azblob starting")
        line = sys.stdin.readline()
        if not line:
            break
        logger.debug(line)
        event = json.loads(line)
        if event["event"] == "init":
            if not validate_ref_name(event["remote"]):
                logger.error(f"invalid ref {event['remote']}")
                sys.stdout.write("{}\n")
                sys.stdout.flush()
                sys.exit(1)
            result = subprocess.run(
                ["git", "remote", "get-url", event["remote"]],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            if result.returncode != 0:
                logger.error(result.stderr.decode("utf-8").strip())
                err = {
                    "error": {
                        "code": 2,
                        "message": f"cannot resolve remote \"{event['remote']}\"",
                    }
                }
                sys.stdout.write(f"{json.dumps(err)}")
                sys.stdout.flush()
                sys.exit(1)
            azblob_uri = result.stdout.decode("utf-8").strip()
            lfs_process = LFSProcess(azblob_uri=azblob_uri)
        elif event["event"] == "upload":
            if lfs_process is not None:
                lfs_process.upload(event)
        elif event["event"] == "download":
            if lfs_process is not None:
                lfs_process.download(event)
