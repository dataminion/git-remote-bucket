# SPDX-FileCopyrightText: 2023-present Amazon.com, Inc. or its affiliates
# SPDX-FileCopyrightText: 2026 Avient Corporation
#
# SPDX-License-Identifier: Apache-2.0

"""Management CLI for Azure Blob git remotes.

Provides ``git-azblob doctor``, ``protect``, ``unprotect``, ``delete-branch``.
"""

from __future__ import annotations

import argparse
import datetime
import sys
import uuid
from typing import Any

from azure.core.exceptions import (
    ClientAuthenticationError,
    HttpResponseError,
)

from ._client import build_container_client
from .backend import DEFAULT_LOCK_TTL_SECONDS
from .common import parse_git_url
from .git import GitError, get_remote_url


class Doctor:
    """Analyzes and repairs an Azure Blob git remote.

    Operates directly on a ``ContainerClient`` (not through ``AzBlobBackend``)
    because the doctor's job is precisely to inspect and surgically modify
    the storage layout when the normal invariants have been violated.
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
        repos = self.analyze_repo()
        for r in repos:
            print(f"{r}:")
            head_ref = "Invalid"
            for ref in repos[r]["refs"]:
                if repos[r]["HEAD"] == ref:
                    head_ref = ref
                ref_value = repos[r]["refs"][ref]
                marker = "*" if ref_value["protected"] else ""
                state = "Ok" if len(ref_value["bundles"]) == 1 else "Multiple refs"
                print(f" {marker} {ref}: {state}")
            if head_ref == "Invalid":
                repos[r]["HEAD"] = head_ref
            print(f"  HEAD: {head_ref}")
        self.fix_issues(repos)

    def analyze_repo(self) -> dict[str, Any]:
        blobs = list(self.container.list_blobs(name_starts_with=self.prefix + "/"))
        repos: dict[str, Any] = {}
        for blob in blobs:
            key = blob.name
            parts = key.split("/")
            # Walk up to find which prefix (repo) this blob belongs to. With
            # `prefix=self.prefix` we are scoped to exactly one repo.
            repo_name = self.prefix
            if repo_name not in repos:
                repos[repo_name] = {"refs": {}, "HEAD": "Missing"}

            # Strip the leading prefix segments
            prefix_segs = self.prefix.split("/")
            relative_parts = parts[len(prefix_segs):]
            if not relative_parts:
                continue

            if relative_parts[0] == "HEAD":
                head_blob = self.container.get_blob_client(key)
                head_ref = (
                    head_blob.download_blob().readall().decode("utf-8").strip()
                )
                repos[repo_name]["HEAD"] = head_ref
                continue

            # The lfs/ subtree holds LFS objects keyed by oid, not refs.
            # Doctor only cares about refs and HEAD; skip LFS blobs so they
            # don't show up as bogus zero-bundle "refs".
            if relative_parts[0] == "lfs":
                continue

            # Ignore lock files in the ref analysis — stale locks are handled
            # separately by list_and_handle_stale_locks.
            if relative_parts[-1].endswith(".lock"):
                continue

            ref = "/".join(relative_parts[:-1])
            leaf = relative_parts[-1]
            if not ref:
                continue
            if ref not in repos[repo_name]["refs"]:
                repos[repo_name]["refs"][ref] = {
                    "protected": False,
                    "bundles": [],
                }
            if leaf == "PROTECTED#":
                repos[repo_name]["refs"][ref]["protected"] = True
            elif leaf.endswith(".bundle"):
                sha = leaf.split(".")[0]
                repos[repo_name]["refs"][ref]["bundles"].append(
                    {"sha": sha, "lastModified": blob.last_modified}
                )
        return repos

    def fix_issues(self, repos: dict[str, Any]) -> None:
        for r in repos:
            for ref in repos[r]["refs"]:
                if len(repos[r]["refs"][ref]["bundles"]) > 1:
                    self.fix_multiple_bundles(repos, r, ref)
            if repos[r]["HEAD"] == "Invalid":
                self.fix_head(repos, r)
        self.list_and_handle_stale_locks()

    def fix_multiple_bundles(
        self, repos: dict[str, Any], repo: str, ref: str
    ) -> None:
        """Interactive recovery: user picks which bundle to keep. The others
        are either deleted (when ``--delete-bundle``) or moved to new branches
        named ``<ref>_<random8>``."""
        print(f"\nFix multiple bundles for repo {repo} and ref {ref}")
        bundles = repos[repo]["refs"][ref]["bundles"]
        for i, b in enumerate(bundles):
            print(f"{i + 1}. {b['sha']} {b['lastModified']}")
        while True:
            try:
                i = int(input("Enter the number of the bundle to keep: "))
                if i <= 0 or i > len(bundles):
                    continue
                keep_sha = bundles[i - 1]["sha"]
                print(f"Keeping {keep_sha}")
                input("Press enter to confirm or Ctrl+C to cancel")
                for b in bundles:
                    sha = b["sha"]
                    if sha == keep_sha:
                        continue
                    src_key = f"{self.prefix}/{ref}/{sha}.bundle"
                    if self.delete_bundle:
                        print(f"Removing {sha}")
                        self.container.get_blob_client(src_key).delete_blob()
                    else:
                        tmp_branch = f"{ref}_{str(uuid.uuid4())[:8]}"
                        dst_key = f"{self.prefix}/{tmp_branch}/{sha}.bundle"
                        print(f"Moving {sha} to new branch {tmp_branch}")
                        src_blob = self.container.get_blob_client(src_key)
                        dst_blob = self.container.get_blob_client(dst_key)
                        dst_blob.start_copy_from_url(src_blob.url)
                        src_blob.delete_blob()
                break
            except ValueError:
                print("Invalid input")

    def fix_head(self, repos: dict[str, Any], repo: str) -> None:
        print(f"\nFix invalid HEAD for repo {repo}")
        heads = [k for k in repos[repo]["refs"] if "heads" in k]
        for i, head in enumerate(heads):
            print(f"{i + 1}. {head.split('/')[-1]}")
        while True:
            try:
                i = int(input("Enter the number of the branch to use as head: "))
                if i <= 0 or i > len(heads):
                    continue
                head = heads[i - 1]
                print(f"Setting {head} as HEAD")
                self.container.get_blob_client(
                    f"{self.prefix}/HEAD"
                ).upload_blob(head.encode("utf-8"), overwrite=True)
                break
            except ValueError:
                print("Invalid input")

    def list_and_handle_stale_locks(self) -> list[tuple[str, int]]:
        """Scan for ``.lock`` blobs older than ``self.lock_ttl_seconds``.
        Returns ``[(key, age_seconds), ...]``; deletes them when
        ``self.delete_stale_locks`` is True."""
        print("\nScanning for stale locks...")
        blobs = list(
            self.container.list_blobs(name_starts_with=self.prefix + "/")
        )
        now = datetime.datetime.now(datetime.timezone.utc)
        stale: list[tuple[str, int]] = []
        for b in blobs:
            if not b.name.endswith(".lock"):
                continue
            if b.last_modified is None:
                continue
            age = (now - b.last_modified).total_seconds()
            if age > self.lock_ttl_seconds:
                stale.append((b.name, int(age)))

        if not stale:
            print("No stale locks found.")
            return stale

        print("Found stale locks:")
        for key, age in stale:
            print(f" - {key} (age: {age}s)")

        if self.delete_stale_locks:
            print("\nDeleting stale locks...")
            for key, _ in stale:
                try:
                    self.container.get_blob_client(key).delete_blob()
                    print(f"Deleted {key}")
                except HttpResponseError as e:
                    print(f"Failed to delete {key}: {e}")
        else:
            print("\nRun with --delete-stale-locks to remove them automatically.")
        return stale


class ManageBranch:
    """Manages a single named branch on the remote."""

    def __init__(self, container_client, prefix: str, branch: str) -> None:
        self.container = container_client
        self.prefix = prefix
        self.branch = branch
        if not self.get_branch_content():
            raise ValueError(f"Branch {self.branch} does not exist")

    def process_cmd(self, cmd: str) -> None:
        if cmd == "delete-branch":
            self.delete_branch()
        elif cmd == "protect":
            self.protect_branch()
        elif cmd == "unprotect":
            self.unprotect_branch()

    def get_branch_content(self) -> list:
        return list(
            self.container.list_blobs(
                name_starts_with=f"{self.prefix}/refs/heads/{self.branch}/"
            )
        )

    def delete_branch(self) -> None:
        objs = self.get_branch_content()
        resp = input(f"Delete {self.branch} branch [yes/no]: ")
        if resp.lower() == "yes":
            for obj in objs:
                self.container.get_blob_client(obj.name).delete_blob()
            print(f"Branch {self.branch} has been deleted")
        else:
            print("Aborted")

    def protect_branch(self) -> None:
        sentinel = f"{self.prefix}/refs/heads/{self.branch}/PROTECTED#"
        self.container.get_blob_client(sentinel).upload_blob(b"", overwrite=True)
        print(f"Branch {self.branch} is now protected")

    def unprotect_branch(self) -> None:
        sentinel = f"{self.prefix}/refs/heads/{self.branch}/PROTECTED#"
        self.container.get_blob_client(sentinel).delete_blob()
        print(f"Branch {self.branch} is now unprotected")


def main() -> None:  # noqa: C901
    """Console-script entry point for ``git-azblob``."""
    parser = argparse.ArgumentParser(prog="git-azblob")
    parser.add_argument("command")
    parser.add_argument(
        "remote",
        help="The git remote name (e.g., origin) of an azblob:// remote",
    )
    parser.add_argument(
        "-d",
        "--delete-bundle",
        action="store_true",
        help="Delete the bundle instead of creating a new branch",
    )
    parser.add_argument(
        "--lock-ttl",
        type=int,
        default=DEFAULT_LOCK_TTL_SECONDS,
        help=(
            f"Seconds after which a lock is considered stale "
            f"(default: {DEFAULT_LOCK_TTL_SECONDS})"
        ),
    )
    parser.add_argument(
        "--delete-stale-locks",
        action="store_true",
        help="Delete stale lock files found during doctor run",
    )
    parser.add_argument(
        "branch",
        type=str,
        nargs="?",
        default=None,
        help="Branch to manage (for protect/unprotect/delete-branch)",
    )
    args = parser.parse_args()

    try:
        remote_url = get_remote_url(args.remote)
    except GitError as e:
        sys.stderr.write(f"fatal: {e}\n")
        sys.exit(1)

    _scheme, container_name, prefix = parse_git_url(remote_url)
    if container_name is None or prefix is None:
        sys.stderr.write(f"fatal: invalid remote URL '{remote_url}'\n")
        sys.exit(1)

    try:
        container_client = build_container_client(container_name)
        if args.command == "doctor":
            Doctor(
                container_client,
                prefix,
                delete_bundle=args.delete_bundle,
                lock_ttl_seconds=args.lock_ttl,
                delete_stale_locks=args.delete_stale_locks,
            ).run()
        elif args.command in ("delete-branch", "protect", "unprotect"):
            if args.branch is None:
                sys.stderr.write("fatal: branch argument is required\n")
                sys.exit(1)
            try:
                ManageBranch(container_client, prefix, args.branch).process_cmd(
                    args.command
                )
            except ValueError as e:
                sys.stderr.write(f"fatal: {e}\n")
                sys.exit(1)
        else:
            sys.stderr.write(f"fatal: unknown command '{args.command}'\n")
            sys.exit(1)
        sys.exit(0)
    except ClientAuthenticationError as e:
        sys.stderr.write(f"fatal: invalid credentials: {e}\n")
        sys.exit(1)
    except HttpResponseError as e:
        sys.stderr.write(f"fatal: Azure storage error: {e}\n")
        sys.exit(1)
