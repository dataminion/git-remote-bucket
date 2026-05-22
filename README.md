# git-remote-azblob

A Git remote helper and Git LFS custom transfer that uses **Azure Blob
Storage** as a serverless Git remote. Works in both commercial Azure and
**Azure US Government (GCC High)**.

`git push azblob://…` puts an immutable [git bundle](https://git-scm.com/docs/git-bundle)
for each ref into a configurable container in a storage account. `git
clone azblob://…` reads it back. Per-ref locking keeps concurrent pushes
honest. LFS-tracked files travel as separate blobs under the same
prefix.

This is an Avient internal fork of [awslabs/git-remote-s3](https://github.com/awslabs/git-remote-s3),
re-targeted from Amazon S3 to Azure Blob Storage. See
[*Differences from upstream*](#differences-from-upstream) below.

## Table of contents

- [Quickstart](#quickstart)
- [Installation](#installation)
- [Configuration](#configuration)
- [Use cases](#use-cases)
  - [Create a new repo](#create-a-new-repo)
  - [Clone a repo](#clone-a-repo)
  - [Branches](#branches)
  - [LFS](#lfs)
  - [Repo as a deploy artifact source (`azblob+zip://`)](#repo-as-a-deploy-artifact-source-azblobzip)
- [Management commands](#management-commands)
  - [`git-azblob protect` / `unprotect`](#git-azblob-protect--unprotect)
  - [`git-azblob delete-branch`](#git-azblob-delete-branch)
  - [`git-azblob doctor`](#git-azblob-doctor)
- [URL scheme reference](#url-scheme-reference)
- [Storage layout — how it works](#storage-layout--how-it-works)
- [Authentication](#authentication)
  - [GCC High and conditional access](#gcc-high-and-conditional-access)
- [Required Azure permissions (RBAC)](#required-azure-permissions-rbac)
- [Troubleshooting](#troubleshooting)
- [Differences from upstream](#differences-from-upstream)
- [Development](#development)
- [License](#license)

## Quickstart

```bash
# Install the helper (current Avient internal location — see Installation below)
pip install 'git+https://github.com/dataminion/git-remote-azblob.git@azure-port'

# One-time per shell (or set in ~/.zshrc or similar)
export AZURE_STORAGE_ACCOUNT=stplmgmtdeploy01
export AZURE_AUTHORITY_HOST=https://login.microsoftonline.us/   # GCC High
az login --scope https://storage.azure.com/.default

git init my-repo && cd my-repo
echo hello > hello.txt && git add . && git commit -m "init"
git remote add origin azblob://repos/myteam/my-repo
git push -u origin main
```

For commercial Azure, omit `AZURE_AUTHORITY_HOST`.

## Installation

`git-remote-azblob` is a Python 3.10+ package. **It is not published to
public PyPI** — this is an Avient internal fork. Install directly from
the GitHub repo:

```bash
# Pin to the current dev branch
pip install 'git+https://github.com/dataminion/git-remote-azblob.git@azure-port'

# Or pin to a tag once one is published, e.g.:
# pip install 'git+https://github.com/dataminion/git-remote-azblob.git@v1.0.0'
```

For local development:

```bash
git clone https://github.com/dataminion/git-remote-azblob.git
cd git-remote-azblob
python3.13 -m venv .venv
.venv/bin/pip install -e .
```

It registers four console scripts on your PATH:

| Binary | What it does |
|---|---|
| `git-remote-azblob` | The Git remote helper. Git invokes this automatically when it sees an `azblob://` URL. |
| `git-remote-azblob+zip` | Same as above, with auto-generated `repo.zip` artifacts (see [`azblob+zip://`](#repo-as-a-deploy-artifact-source-azblobzip)). |
| `git-lfs-azblob` | LFS custom transfer agent. Run `git-lfs-azblob install` once per repo to register. |
| `git-azblob` | Management CLI: `doctor`, `protect`, `unprotect`, `delete-branch`. |

You also need:

- `git` (any modern version)
- `git-lfs` if you use LFS (`brew install git-lfs` on macOS, `apt install git-lfs` on Debian/Ubuntu)
- An Azure account, a storage account, and a container

## Configuration

Three environment variables control how the helper talks to Azure. All
are honored by every console script.

| Env var | Required? | Purpose |
|---|---|---|
| `AZURE_STORAGE_ACCOUNT` | Yes (for identity-based auth) | Storage account name, e.g. `stplmgmtdeploy01`. Not in the URL. |
| `AZURE_AUTHORITY_HOST` | Required **only for GCC High** | Set to `https://login.microsoftonline.us/` for US Government tenants. Defaults to commercial otherwise. |
| `AZURE_STORAGE_ENDPOINT_SUFFIX` | Optional override | e.g. `blob.core.usgovcloudapi.net`. Auto-derived from `AZURE_AUTHORITY_HOST` if unset. |
| `AZURE_STORAGE_CONNECTION_STRING` | Optional | When set, takes precedence over identity auth. Useful for local dev against Azurite. |
| `GIT_REMOTE_AZBLOB_VERBOSE` | Optional | `1` / `true` / `yes` → INFO-level logging to stderr from the helper. |
| `GIT_REMOTE_AZBLOB_LOCK_TTL_SECONDS` | Optional | Override the 60s stale-lock TTL. |

For a GCC High shell session, the minimum is:

```bash
export AZURE_STORAGE_ACCOUNT=<your-account>
export AZURE_AUTHORITY_HOST=https://login.microsoftonline.us/
```

The endpoint suffix is derived: gov authority → `blob.core.usgovcloudapi.net`,
otherwise → `blob.core.windows.net`.

## Use cases

### Create a new repo

```bash
mkdir my-repo && cd my-repo
git init -b main
git remote add origin azblob://repos/myteam/my-repo

echo hello > hello.txt
git add hello.txt
git commit -m "init"
git push -u origin main
```

The first push creates the storage layout (see [below](#storage-layout--how-it-works))
and points the remote `HEAD` blob at the first pushed branch. Subsequent
pushes replace the bundle for the affected ref.

Any path-shaped prefix is fine. The `<org>/<repo>` two-segment pattern
shown here (`myteam/my-repo`) mirrors GitHub's mental model; you can go
deeper (`platform/migration/workers`) or shallower (`my-repo`).

### Clone a repo

```bash
git clone azblob://repos/myteam/my-repo
```

Standard git semantics. The first remote SHA is read from `HEAD`; refs
are listed from blob names; bundles download and unbundle locally.

### Branches

Branches work normally:

```bash
git checkout -b feature/x
git push -u origin feature/x
```

Each branch maps to its own blob path: `<prefix>/refs/heads/<branch>/<sha>.bundle`.
Force-pushes (`git push --force`) work against unprotected branches and
are refused against [protected](#git-azblob-protect--unprotect) ones.

### LFS

LFS-tracked files are stored as separate blobs at `<prefix>/lfs/<oid>` —
content-addressed by the LFS object ID. The helper is idempotent: pushing
a file with the same OID twice doesn't re-upload.

First-time setup in a fresh repo:

```bash
git lfs install                  # one-time per machine
git-lfs-azblob install           # registers our standalone transfer
git lfs track "*.bin"
git add .gitattributes
echo binary > sample.bin && git add sample.bin
git commit -m "binary"
git push -u origin main
```

`git-lfs-azblob install` writes an absolute path to git config so it
works from any subsequent git invocation, including ones spawned by
hooks or CI.

**Cloning a repo that uses LFS:** `git clone` succeeds, but the working
tree LFS files fail to materialize until you register the custom
transfer in the new repo:

```bash
git clone azblob://repos/myteam/my-repo
cd my-repo
git-lfs-azblob install
git reset --hard main
```

After `git reset --hard`, LFS pulls each `<prefix>/lfs/<oid>` blob and
populates the working tree.

### Repo as a deploy artifact source (`azblob+zip://`)

Use the `azblob+zip://` scheme to also publish a `repo.zip` archive next
to each ref's bundle. Useful for deploy targets that expect a zip
artifact:

```bash
git remote add origin azblob+zip://repos/myteam/my-repo
git push -u origin main
# Now there is a blob at <prefix>/refs/heads/main/repo.zip
# carrying commit-message metadata via x-ms-meta-codepipeline-artifact-revision-summary.
```

This is the migration path away from manual zip-then-upload deploy
workflows. Deploy targets keep fetching a zip; producers move to
committing.

## Management commands

### `git-azblob protect` / `unprotect`

Mark a branch protected to refuse force-pushes (the helper ignores `+`
on the ref). Implementation is a sentinel blob at
`<prefix>/refs/heads/<branch>/PROTECTED#`.

```bash
git-azblob protect origin main
git-azblob unprotect origin main
```

### `git-azblob delete-branch`

Removes all blobs under `<prefix>/refs/heads/<branch>/` (interactive
confirmation prompt).

```bash
git-azblob delete-branch origin old-experiment
```

### `git-azblob doctor`

Walks the prefix and reports the state of every ref. Detects and offers
to fix two corruption modes:

1. **Multiple bundles for the same ref.** Can happen if two pre-locking
   clients pushed simultaneously (no longer possible with the lock, but
   doctor knows how to clean up legacy state). Lets you pick which
   bundle to keep; the others are either moved to a sibling branch with
   a random suffix (default — preserves the history) or deleted
   (`--delete-bundle`).
2. **Stale `LOCK#.lock` files.** With `--delete-stale-locks`, removes
   any lock blob older than `--lock-ttl <seconds>` (default 60).

```bash
git-azblob doctor origin                               # interactive report
git-azblob doctor origin --delete-stale-locks          # cleanup mode
```

## URL scheme reference

```
azblob://<container>/<prefix>
azblob+zip://<container>/<prefix>
```

- `<container>` — Azure container name. 3–63 chars, lowercase + digits +
  hyphens (Azure's container naming rules; the parser rejects invalid
  forms early).
- `<prefix>` — A multi-segment blob-name prefix that identifies the
  repo. Conventionally `<org>/<repo>` but any depth is fine. Multiple
  repos share a single container by using different prefixes.
- The **storage account name is not in the URL.** It comes from
  `AZURE_STORAGE_ACCOUNT`. This deliberately decouples auth+endpoint
  from how individual repos are named.

## Storage layout — how it works

A single container holds many repos, distinguished by prefix. Each
repo's layout:

```
<prefix>/HEAD                                       text — the default ref
<prefix>/refs/heads/<branch>/<sha>.bundle           one git bundle per ref
<prefix>/refs/heads/<branch>/PROTECTED#             empty — protection sentinel
<prefix>/refs/heads/<branch>/LOCK#.lock             empty — per-ref push mutex
<prefix>/refs/heads/<branch>/repo.zip               only for azblob+zip://
<prefix>/refs/tags/<tag>/<sha>.bundle               tags follow the same shape
<prefix>/lfs/<oid>                                  LFS objects (content-addressed)
```

**Per-ref locking** uses Azure's `If-None-Match: *` semantics (via the
SDK's `overwrite=False`). The first client to acquire wins; the second
gets a `ResourceExistsError` and is told to retry. Locks older than
`lock_ttl_seconds` (default 60) are considered stale and a fresh client
can take them over. The `LOCK#.lock` blob is deleted in the `finally`
block of every push.

**Bundle replacement** is "upload new, then delete old" — ordered so a
crash mid-push never leaves the ref empty.

**Multipart concurrency** for both upload and download is 8 parallel
chunks (the Azure SDK's `max_concurrency=8`).

## Authentication

By default the helper uses `azure.identity.DefaultAzureCredential`, which
tries (in order):

1. Environment variables (`AZURE_CLIENT_ID` etc.) — service principals
2. Workload identity (Kubernetes / AKS)
3. Managed identity (when running on Azure compute)
4. Azure CLI (`az login`)
5. Visual Studio Code, Azure Developer CLI, etc.

For developer machines the Azure CLI path is most common — `az login`
once and you're set, until your token expires.

If `AZURE_STORAGE_CONNECTION_STRING` is set, it takes precedence and the
helper uses shared-key auth. This is intended for local dev against
[Azurite](https://learn.microsoft.com/azure/storage/common/storage-use-azurite),
not production.

### GCC High and conditional access

Avient's tenant (and most regulated tenants) enforces a **conditional
access policy that caps Azure CLI tokens to about 4 hours**. When your
token expires you'll see:

```
fatal: invalid credentials: DefaultAzureCredential failed to retrieve a token …
    AzureCliCredential: ERROR: AADSTS70043: The refresh token has
    expired or is invalid due to sign-in frequency checks by
    conditional access.
```

Re-authenticate with a storage-scoped request:

```bash
az login --scope https://storage.azure.com/.default
```

The `--scope` is the important bit — it requests a token specifically
for the storage data plane that satisfies the CA policy. Plain `az login`
gets you an ARM token that won't pass the storage-data CA condition.

## Required Azure permissions (RBAC)

The helper uses **data-plane** access to blob storage, which is a
separate concept from control-plane (Owner / Contributor on the
resource).

| Role | Sufficient? | Scope |
|---|---|---|
| `Storage Blob Data Owner` | Yes | Container or storage account |
| `Storage Blob Data Contributor` | Yes | Container or storage account |
| `Storage Blob Data Reader` | Read-only (clone but not push) | Container or storage account |

Control-plane roles (`Owner`, `Contributor`, `Storage Account
Contributor`) do **not** grant data-plane access. This trips up first-time
operators routinely.

**Recommended:** assign `Storage Blob Data Contributor` (or `Owner` if
the user needs to also manage `PROTECTED#`) scoped to the container, not
the whole account. This minimizes blast radius and lets multiple teams
share an account.

For team-isolation patterns (give `infosec/*` to one team and
`platform/*` to another), use **role assignment ABAC conditions** —
container-level RBAC plus a path-prefix condition:

```
@Resource[Microsoft.Storage/storageAccounts/blobServices/containers/blobs:path]
    StringStartsWith 'infosec/'
```

## Troubleshooting

### `fatal: invalid credentials …`

You're either not logged in, or your token expired. See [GCC High and
conditional access](#gcc-high-and-conditional-access) above. Run:

```bash
az login --scope https://storage.azure.com/.default
```

### `fatal: Azure storage error: … AuthorizationPermissionMismatch`

Your principal lacks data-plane RBAC. See [Required Azure permissions](#required-azure-permissions-rbac).
You can verify with:

```bash
az role assignment list --assignee <you@your-tenant.com> \
  --scope /subscriptions/.../storageAccounts/<name>/blobServices/default/containers/<container> \
  --include-inherited
```

### `fatal: container not found`

The container doesn't exist in the named storage account. Create it:

```bash
az storage container create --account-name <account> --name <container> \
  --auth-mode login --public-access off
```

### `error refs/heads/<branch> "failed to acquire ref lock …"`

Another client is pushing to the same ref, or a previous push died
without releasing its lock. Wait 60s and retry; if it persists,
inspect/clean stale locks:

```bash
git-azblob doctor origin --delete-stale-locks
```

### `Error downloading object: <file>: Smudge error: … EOF` (LFS)

The LFS custom transfer isn't registered for the current repo, or its
path in git config can't be found. Run:

```bash
git-lfs-azblob install
git reset --hard main
```

### Helper isn't being found at all

Git's error is `git: 'remote-azblob' is not a git command. See 'git --help'.`
That means `git-remote-azblob` isn't on PATH. If you installed inside a
venv, activate it or add `<venv>/bin` to PATH:

```bash
source /path/to/venv/bin/activate
```

## Differences from upstream

This fork incorporates two bug fixes that also apply to the upstream
[awslabs/git-remote-s3](https://github.com/awslabs/git-remote-s3) (which
shipped without test coverage on `lfs.py` or `manage.py`):

1. **LFS install stores an absolute path to the transfer binary.**
   Upstream stores the bare name `git-lfs-s3`, which git-lfs may fail
   to find when it spawns the transfer from a non-shell context. Our
   `git-lfs-azblob install` resolves the absolute path at install time
   via `shutil.which`.
2. **Doctor skips the `lfs/` subtree and `.lock` files when analyzing
   refs.** Upstream's `analyze_repo` treats every blob under the prefix
   as a potential ref, including LFS objects. With LFS-using repos this
   produces "lfs: Multiple refs" output and (worse) lets the interactive
   `fix_multiple_bundles` flow delete LFS objects. Our fork filters them
   out explicitly.

Both fixes have integration test coverage at `test/integration/`.

Beyond the bug fixes, this fork is a wholesale re-targeting:

- **Storage:** Amazon S3 → Azure Blob Storage
- **Auth:** boto3 profile lookup → `azure.identity.DefaultAzureCredential`
  with sovereign-cloud awareness
- **URL scheme:** `s3://[profile@]bucket/prefix` → `azblob://container/prefix`
  (storage account lives in env, not URL)
- **GCC High first-class support** — gov endpoint suffix and authority
  derivation are built in
- **Storage / protocol split:** the upstream's monolithic `S3Remote`
  class is split into `AzBlobBackend` (pure storage operations) and
  `AzBlobRemoteHelper` (stdin/stdout protocol shim). This is the seam
  along which a future GCC High-native git-over-HTTPS service could
  import `AzBlobBackend` directly without dragging in the remote-helper
  protocol code.

## Development

### Running the test suite

```bash
python3.13 -m venv .venv
.venv/bin/pip install -e . pytest
.venv/bin/pytest test/                  # 76 unit tests (mocked Azure SDK)
```

For the full suite including the wire-level Azurite integration tests:

```bash
# One-time
cd tools && npm install && cd ..

# Each test run
./tools/node_modules/.bin/azurite-blob \
  --location ./tools/azurite-data \
  --silent \
  --blobHost 127.0.0.1 \
  --blobPort 10000 \
  --skipApiVersionCheck &

.venv/bin/pytest test/                  # 76 unit + 14 integration = 90
```

The integration tests auto-skip when Azurite isn't reachable, so running
`pytest test/` without Azurite still runs the unit suite.

### CI

GitHub Actions workflow at `.github/workflows/python-pytest.yml` runs
Python 3.13 + Azurite on every push and PR.

### Architecture

- `git_remote_azblob/_client.py` — Azure SDK client factory with
  sovereign-cloud awareness
- `git_remote_azblob/backend.py` — `AzBlobBackend`: pure storage
  operations (list refs, get/put bundle, acquire/release lock, HEAD I/O)
- `git_remote_azblob/helper.py` — `AzBlobRemoteHelper`: Git remote-helper
  protocol shim (stdin/stdout state machine) that delegates all storage
  to the backend, plus the `git-remote-azblob` `main()` console entry
- `git_remote_azblob/lfs.py` — LFS custom transfer agent
- `git_remote_azblob/manage.py` — `Doctor` + `ManageBranch` + the
  `git-azblob` CLI
- `git_remote_azblob/git.py` — pure subprocess wrappers around git
  (`bundle`, `rev-parse`, `is_ancestor`, ...) — unchanged from upstream

## License

Apache License 2.0. See [`LICENSE`](LICENSE).

This project is a fork of
[awslabs/git-remote-s3](https://github.com/awslabs/git-remote-s3),
licensed under Apache 2.0. See [`NOTICE`](NOTICE) for attribution and
[`THIRD_PARTY_NOTICE.md`](THIRD_PARTY_NOTICE.md) for third-party
component notices.
