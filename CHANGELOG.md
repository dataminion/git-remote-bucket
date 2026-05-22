# Changelog

## 1.0.0 — 2026-05-22

First Azure release. This is a fork of
[awslabs/git-remote-s3](https://github.com/awslabs/git-remote-s3) at
version 0.3.2, re-targeted from Amazon S3 to Azure Blob Storage with
first-class GCC High support.

### Added

- **`azblob://` and `azblob+zip://` URL schemes.** The storage account
  name lives in the `AZURE_STORAGE_ACCOUNT` environment variable, not in
  the URL; the URL form is `azblob://<container>/<prefix>`.
- **Sovereign-cloud awareness.** `AZURE_AUTHORITY_HOST` is honored to
  switch between commercial (`blob.core.windows.net`) and GCC High
  (`blob.core.usgovcloudapi.net`) endpoints automatically.
- **Identity-based auth via `azure.identity.DefaultAzureCredential`.**
  No account keys in URLs or git config.
- **Storage / protocol split.** `AzBlobBackend` (pure storage
  operations) and `AzBlobRemoteHelper` (stdin/stdout protocol shim) are
  separate modules. A future GCC High-native git-over-HTTPS service can
  import `AzBlobBackend` directly without the remote-helper protocol
  code.
- **`AZURE_STORAGE_CONNECTION_STRING` mode** for local development
  against Azurite. Takes precedence over identity auth when set.
- **`tools/`** directory with project-local Azurite installation and a
  README. No sudo or global npm install required.
- **GitHub Actions workflow** that installs Azurite and runs the full
  test suite (unit + integration) on every push and PR.
- **Test suite** — 90 tests total:
  - 17 URL parsing (translated from upstream's 16, plus rejection of
    `az://` to avoid Azure-CLI collision)
  - 33 helper + parallel-fetch (translated from upstream)
  - 26 LFS + management (new — upstream shipped these modules with no
    tests)
  - 14 Azurite-backed integration tests (backend wire-level + git
    subprocess end-to-end)

### Fixed (relative to upstream)

- **`install()` stores an absolute path** to the LFS transfer binary
  rather than relying on `PATH` lookup. The upstream's bare-name
  approach fails when git-lfs spawns the transfer from a context whose
  `PATH` doesn't include the binary (e.g., a fresh clone immediately
  followed by `git reset --hard`). Fixed via `shutil.which`.
- **Doctor skips the `lfs/` subtree and `.lock` files** in ref
  analysis. Upstream's `analyze_repo` treats every blob under the
  prefix as a candidate ref, which causes LFS-using repos to display
  bogus "lfs: Multiple refs" output and lets the interactive
  `fix_multiple_bundles` recovery flow accidentally delete LFS objects.

### Validated against

- **Real GCC High**: end-to-end smoke testing against
  `stplmgmtdeploy01/repos` in the Avient Platform Management
  subscription. Scenarios verified: push (initial + replace), clone,
  LFS round-trip, force-push (allowed + refused on protected), doctor
  stale-lock cleanup, concurrent push lock contention from two
  separate working trees.
- **Azurite**: full automated test suite passes on every commit via CI.

### Diverged from upstream at

awslabs/git-remote-s3 commit `913dbe1` (released as `0.3.2` on PyPI).
