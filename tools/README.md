# tools/

Local-only tooling for development. Nothing here ships in the published
package.

## Azurite (for integration tests)

[Azurite](https://learn.microsoft.com/azure/storage/common/storage-use-azurite)
is Microsoft's official local emulator for Azure Storage. The integration
tests under `test/integration/` use Azurite so they can run without real
Azure credentials.

### Install (one-time)

```bash
cd tools
npm install
```

This installs Azurite into `tools/node_modules/` (gitignored).

### Run

```bash
cd tools
./node_modules/.bin/azurite-blob \
    --location azurite-data \
    --silent \
    --blobHost 127.0.0.1 \
    --blobPort 10000 \
    --skipApiVersionCheck
```

The `--skipApiVersionCheck` flag is necessary because the current
`azure-storage-blob` Python SDK uses an API version that Azurite's
shipping check rejects (Microsoft's own SDK is ahead of their emulator's
version check; the wire protocol works fine).

### Run the integration tests

With Azurite running, `pytest test/integration/` will exercise the full
stack against the emulator. If Azurite isn't reachable, those tests
auto-skip — the unit test suite under `test/` still runs.
