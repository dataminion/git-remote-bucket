# SPDX-FileCopyrightText: 2023-present Amazon.com, Inc. or its affiliates
# SPDX-FileCopyrightText: 2026 Avient Corporation
#
# SPDX-License-Identifier: Apache-2.0

"""Git remote helper for Azure Blob Storage.

Stdin/stdout protocol shim. Git invokes this when it encounters an
``azblob://`` or ``azblob+zip://`` remote URL. The class translates Git's
``list`` / ``fetch`` / ``push`` / ``option`` commands into calls against
``AzBlobBackend``.
"""

from __future__ import annotations

import concurrent.futures
import logging
import os
import re
import sys
import tempfile
from threading import Lock
from typing import Optional

from azure.core.exceptions import (
    ClientAuthenticationError,
    HttpResponseError,
    ResourceNotFoundError,
)

from . import git
from ._client import build_container_client
from .backend import (
    AzBlobBackend,
    ContainerNotFoundError,
    NotAuthorizedError,
)
from .common import parse_git_url
from .enums import UriScheme

logger = logging.getLogger(__name__)

# Early verbosity via env var (mirrors upstream's GIT_REMOTE_S3_VERBOSE).
if "helper" in __name__:
    verbose_env = os.environ.get("GIT_REMOTE_AZBLOB_VERBOSE", "").lower() in (
        "1",
        "true",
        "yes",
    )
    log_level = logging.INFO if verbose_env else logging.ERROR
    logging.basicConfig(
        level=log_level,
        stream=sys.stderr,
        format="%(name)s: %(levelname)s: %(message)s",
    )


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

    # --- simple protocol commands -----------------------------------------

    def cmd_capabilities(self) -> None:
        sys.stdout.write("*push\n")
        sys.stdout.write("*fetch\n")
        sys.stdout.write("option\n")
        sys.stdout.write("\n")
        sys.stdout.flush()

    def cmd_option(self, arg: str) -> None:
        parts = arg.split(" ")[1:]
        if len(parts) != 2:
            sys.stdout.write("unsupported\n")
            sys.stdout.flush()
            return
        option, value = parts
        if option == "verbosity" and int(value) >= 2:
            logging.getLogger().setLevel(logging.INFO)
            logger.setLevel(logging.INFO)
            sys.stdout.write("ok\n")
        else:
            sys.stdout.write("unsupported\n")
        sys.stdout.flush()

    # --- list -------------------------------------------------------------

    def cmd_list(self, *, for_push: bool = False) -> None:
        objs = self.backend.list_refs()
        logger.info(objs)

        if not for_push:
            try:
                head = self.backend.get_remote_head()
                logger.info(f"HEAD=[{head}]")
                for o in objs:
                    ref = "/".join(o.split("/")[:-1])
                    if ref == head:
                        sys.stdout.write(f"@{ref} HEAD\n")
                        break
            except ResourceNotFoundError:
                pass  # missing HEAD is fine

        for o in [x for x in objs if re.match(r".+/.+/.+/[a-f0-9]{40}\.bundle", x)]:
            elements = o.split("/")
            sha = elements[-1].split(".")[0]
            sys.stdout.write(f"{sha} {'/'.join(elements[:-1])}\n")

        sys.stdout.write("\n")
        sys.stdout.flush()

    # --- fetch ------------------------------------------------------------

    def cmd_fetch(self, args: str) -> None:
        sha, ref = args.split(" ")[1:]
        with self.fetched_refs_lock:
            if sha in self.fetched_refs:
                return
        logger.info(f"fetch {sha} {ref}")
        temp_dir: Optional[str] = None
        try:
            temp_dir = tempfile.mkdtemp(prefix="git_remote_azblob_fetch_")
            bundle_path = f"{temp_dir}/{sha}.bundle"
            self.backend.get_bundle(ref, sha, bundle_path)
            logger.info(f"fetched {bundle_path} {ref}")
            git.unbundle(folder=temp_dir, sha=sha, ref=ref)
            with self.fetched_refs_lock:
                self.fetched_refs.append(sha)
        finally:
            if temp_dir is not None:
                bundle_path = f"{temp_dir}/{sha}.bundle"
                if os.path.exists(bundle_path):
                    os.remove(bundle_path)

    def process_fetch_cmds(self, cmds: list[str]) -> None:
        if not cmds:
            return
        logger.info(f"Processing {len(cmds)} fetch commands in parallel")
        with concurrent.futures.ThreadPoolExecutor() as executor:
            futures = [executor.submit(self.cmd_fetch, c) for c in cmds]
            concurrent.futures.wait(futures)
        logger.info(f"Completed processing {len(cmds)} fetch commands")

    # --- push -------------------------------------------------------------

    def cmd_push(self, args: str) -> str:  # noqa: C901
        force_push = False
        local_ref, remote_ref = args.split(" ")[1].split(":")
        if not local_ref:
            return self.backend.remove_remote_ref(remote_ref)
        if local_ref.startswith("+"):
            force_push = not self.backend.is_protected(remote_ref)
            logger.info(f"Force push {force_push}")
            local_ref = local_ref[1:]

        logger.info(f"push !{local_ref}! !{remote_ref}!")
        temp_dir = tempfile.mkdtemp(prefix="git_remote_azblob_push_")

        existing = self.backend.get_bundles_for_ref(remote_ref)
        if len(existing) > 1:
            return (
                f'error {remote_ref} "multiple bundles exists on server. '
                f'Run git-azblob doctor to fix."?\n'
            )

        old_blob_name = existing[0].name if len(existing) == 1 else None
        sha: Optional[str] = None
        lock_key: Optional[str] = None
        try:
            sha = git.rev_parse(local_ref)
            if old_blob_name:
                remote_sha = old_blob_name.split("/")[-1].split(".")[0]
                if not force_push and not git.is_ancestor(remote_sha, sha):
                    return (
                        f'error {remote_ref} '
                        f'"remote ref is not ancestor of {local_ref}."?\n'
                    )

            # Create the bundle file before acquiring the lock (local op)
            temp_file = git.bundle(folder=temp_dir, sha=sha, ref=local_ref)

            # Acquire per-ref lock
            lock_key = self.backend.acquire_lock(remote_ref)
            if not lock_key:
                lock_path = f"{self.backend.prefix}/{remote_ref}/LOCK#.lock"
                return (
                    f'error {remote_ref} '
                    f'"failed to acquire ref lock at {lock_path}. '
                    f'Another client may be pushing. If this persists beyond '
                    f'{self.backend.lock_ttl_seconds}s, run git-azblob doctor '
                    f'--lock-ttl {self.backend.lock_ttl_seconds} to inspect and '
                    f'optionally clear stale locks."?\n'
                )

            # Re-check now that we hold the lock — another client may have raced
            current = self.backend.get_bundles_for_ref(remote_ref)
            if len(current) > 1:
                return (
                    f'error {remote_ref} "multiple bundles exists for the same '
                    f'ref on server. Run git-azblob doctor to fix."\n'
                )
            current_old = current[0].name if len(current) == 1 else None
            if (
                old_blob_name is not None
                and current_old is not None
                and current_old != old_blob_name
            ):
                return f'error {remote_ref} "stale remote. Please fetch and retry."?\n'

            self.backend.put_bundle(remote_ref, sha, temp_file)
            self.backend.init_remote_head(remote_ref)
            logger.info(f"pushed {temp_file} to {remote_ref}")

            if old_blob_name:
                self.backend.delete_blob(old_blob_name)

            if self.backend.uri_scheme == UriScheme.AZBLOB_ZIP:
                commit_msg = git.get_last_commit_message()
                archive_path = git.archive(folder=temp_dir, ref=local_ref)
                self.backend.put_zip_archive(
                    remote_ref, sha, archive_path, commit_msg
                )
                logger.info(
                    f"pushed {archive_path} to "
                    f"{self.backend.prefix}/{remote_ref}/repo.zip "
                    f"with message {commit_msg}"
                )

            return f"ok {remote_ref}\n"
        except git.GitError:
            logger.info(f"fatal: {local_ref} not found")
            return f'error {remote_ref} "{local_ref} not found"?\n'
        except HttpResponseError as e:
            logger.info(f"fatal: {e}")
            return f'error {remote_ref} "{e}"?\n'
        finally:
            if lock_key:
                try:
                    self.backend.release_lock(remote_ref, lock_key)
                except Exception as e:
                    logger.info(f"failed to release lock {lock_key}: {e}")
                    return (
                        f'error {remote_ref} '
                        f'"failed to release lock. You may need to manually '
                        f'remove the lock {lock_key} from the server or use '
                        f'git-azblob doctor to fix."?\n'
                    )
            if sha and os.path.exists(f"{temp_dir}/{sha}.bundle"):
                os.remove(f"{temp_dir}/{sha}.bundle")

    # --- dispatcher -------------------------------------------------------

    def process_cmd(self, cmd: str) -> None:  # noqa: C901
        if cmd.startswith("fetch"):
            if self.mode != Mode.FETCH:
                self.mode = Mode.FETCH
                self.fetch_cmds = []
            self.fetch_cmds.append(cmd.strip())
        elif cmd.startswith("push"):
            if self.mode != Mode.PUSH:
                self.mode = Mode.PUSH
                self.push_cmds = []
            self.push_cmds.append(cmd.strip())
        elif cmd.startswith("option"):
            self.cmd_option(cmd.strip())
        elif cmd.startswith("list for-push"):
            self.cmd_list(for_push=True)
        elif cmd.startswith("list"):
            self.cmd_list()
        elif cmd.startswith("capabilities"):
            self.cmd_capabilities()
        elif cmd == "\n":
            logger.info("empty line")
            if self.mode == Mode.PUSH and self.push_cmds:
                logger.info(f"pushing {self.push_cmds}")
                for res in [self.cmd_push(c) for c in self.push_cmds]:
                    sys.stdout.write(res)
                self.push_cmds = []
            elif self.mode == Mode.FETCH and self.fetch_cmds:
                logger.info(f"fetching {len(self.fetch_cmds)} refs in parallel")
                self.process_fetch_cmds(self.fetch_cmds)
                self.fetch_cmds = []
            sys.stdout.write("\n")
            sys.stdout.flush()
        else:
            sys.stderr.write(f"fatal: invalid command '{cmd}'\n")
            sys.stderr.flush()
            sys.exit(1)


# --- console-script entry point --------------------------------------------


def main() -> None:
    """Console-script entry point for ``git-remote-azblob`` /
    ``git-remote-azblob+zip``. Git invokes this with ``argv = [bin, remote, url]``.
    """
    logger.info(sys.argv)
    if len(sys.argv) < 3:
        sys.stderr.write(
            "fatal: git-remote-azblob: missing remote URL argument.\n"
        )
        sys.exit(1)

    remote = sys.argv[2]
    uri_scheme, container_name, prefix = parse_git_url(remote)
    if container_name is None or prefix is None:
        sys.stderr.write(
            f"fatal: invalid remote '{remote}'. "
            f"Expected azblob://<container>/<prefix>.\n"
        )
        sys.exit(1)

    try:
        container_client = build_container_client(container_name)
        backend = AzBlobBackend(container_client, prefix, uri_scheme=uri_scheme)
        helper = AzBlobRemoteHelper(backend)
        while True:
            line = sys.stdin.readline()
            if not line:
                break
            logger.info(f"cmd: {line}")
            helper.process_cmd(line)

    except BrokenPipeError:
        logger.info("BrokenPipeError")
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        sys.exit(0)
    except OSError as err:
        if err.errno == 22:
            logger.info("BrokenPipeError (Windows)")
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, sys.stdout.fileno())
            sys.exit(0)
        raise
    except ClientAuthenticationError as e:
        sys.stderr.write(f"fatal: invalid credentials: {e}\n")
        sys.exit(1)
    except ContainerNotFoundError as e:
        sys.stderr.write(f"fatal: container not found: {e.container}\n")
        sys.exit(1)
    except NotAuthorizedError as e:
        sys.stderr.write(
            f"fatal: not authorized to perform {e.action} on {e.container}\n"
        )
        sys.exit(1)
    except HttpResponseError as e:
        sys.stderr.write(f"fatal: Azure storage error: {e}\n")
        sys.exit(1)
    except Exception as e:
        logger.info(e)
        sys.stderr.write(
            "fatal: unknown error. Set GIT_REMOTE_AZBLOB_VERBOSE=1 for details.\n"
        )
        sys.exit(1)
