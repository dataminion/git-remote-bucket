# Third-Party Notices

This project includes or interacts with third-party software components and
services. The following is a list of attributions for these components and
related technologies.

## Upstream — git-remote-s3 by AWS Labs

This project began as a fork of [awslabs/git-remote-s3](https://github.com/awslabs/git-remote-s3),
re-targeted from Amazon S3 to Azure Blob Storage. The original work is
authored by Massimiliano Angelino and contributors at Amazon.com, Inc. and
its affiliates, licensed under the Apache License 2.0.

- **Repository:** https://github.com/awslabs/git-remote-s3
- **License:** Apache License 2.0
- **Files derived from upstream:** `git_remote_azblob/git.py`, the bundle
  layout convention, the per-ref lock semantics, and the management CLI
  structure (`Doctor`, `ManageBranch`).

## azure-storage-blob

- **Copyright:** Microsoft Corporation
- **License:** MIT License
- **Repository:** https://github.com/Azure/azure-sdk-for-python

## azure-identity

- **Copyright:** Microsoft Corporation
- **License:** MIT License
- **Repository:** https://github.com/Azure/azure-sdk-for-python

## Azurite (dev-only)

Microsoft's official local emulator for Azure Storage, used by the
integration tests under `test/integration/`. Not shipped in the runtime
package.

- **Copyright:** Microsoft Corporation
- **License:** MIT License
- **Repository:** https://github.com/Azure/Azurite

## git

- **Copyright:** Linus Torvalds and others
- **License:** GNU General Public License version 2.0
- **Repository:** https://github.com/git/git

This project relies on `git` being installed and invokes it as a
subprocess (`git bundle`, `git rev-parse`, `git merge-base`, ...). Source
is not bundled.

## git-lfs

- **Copyright:** GitHub, Inc. and Git LFS contributors
- **License:** MIT License
- **Repository:** https://github.com/git-lfs/git-lfs

The LFS custom-transfer implementation in `git_remote_azblob/lfs.py`
implements the protocol defined by git-lfs but does not bundle its source.

## Azure Blob Storage

- **Copyright:** Microsoft Corporation
- **Service:** This project stores data in Azure Blob Storage (commercial
  Azure and Azure US Government / GCC High).

---

This project implements protocols against, and interacts with, the
above-mentioned software and services. For the most up-to-date dependency
information, check `pyproject.toml`.
