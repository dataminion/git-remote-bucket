# SPDX-FileCopyrightText: 2026 Avient Corporation
#
# SPDX-License-Identifier: Apache-2.0

"""Fixtures for Azurite-backed integration tests.

The unit-test suite (test/conftest.py) mocks the Azure SDK at the
ContainerClient level. These tests skip mocking entirely and exercise the
real Azure Blob REST API protocol against Microsoft's official local
emulator (Azurite). They're slower and depend on Azurite being reachable,
but they catch wire-level bugs that the mocks can't.

Azurite is auto-detected via the well-known dev endpoint
(``http://127.0.0.1:10000``). If it's not running, all tests in this
directory ``pytest.skip``.

To start Azurite locally::

    cd tools
    ./node_modules/.bin/azurite-blob --location azurite-data --silent \
        --blobHost 127.0.0.1 --blobPort 10000

CI: see ``.github/workflows/test.yml``.
"""

from __future__ import annotations

import socket
import time
import uuid
from contextlib import closing

import pytest
from azure.storage.blob import BlobServiceClient

# The well-known Azurite dev account. These credentials are PUBLIC and
# baked into Azurite for local testing only — they have no value outside
# a local emulator and never appear in production.
AZURITE_ACCOUNT_NAME = "devstoreaccount1"
AZURITE_ACCOUNT_KEY = (
    "Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/"
    "K1SZFPTOtr/KBHBeksoGMGw=="
)
AZURITE_BLOB_ENDPOINT = "http://127.0.0.1:10000/devstoreaccount1"
AZURITE_CONNECTION_STRING = (
    "DefaultEndpointsProtocol=http;"
    f"AccountName={AZURITE_ACCOUNT_NAME};"
    f"AccountKey={AZURITE_ACCOUNT_KEY};"
    f"BlobEndpoint={AZURITE_BLOB_ENDPOINT};"
)


def _azurite_reachable(host: str = "127.0.0.1", port: int = 10000, timeout: float = 0.5) -> bool:
    with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as s:
        s.settimeout(timeout)
        try:
            s.connect((host, port))
            return True
        except (OSError, socket.timeout):
            return False


@pytest.fixture(scope="session", autouse=True)
def _require_azurite():
    """Skip the integration suite when Azurite isn't running."""
    if not _azurite_reachable():
        pytest.skip(
            "Azurite is not reachable at 127.0.0.1:10000 — start it with "
            "`./tools/node_modules/.bin/azurite-blob --location tools/azurite-data "
            "--silent --blobHost 127.0.0.1 --blobPort 10000`",
            allow_module_level=True,
        )


@pytest.fixture
def azurite_env(monkeypatch):
    """Set ``AZURE_STORAGE_CONNECTION_STRING`` so the production
    ``build_container_client`` factory targets Azurite for the duration
    of the test."""
    monkeypatch.setenv("AZURE_STORAGE_CONNECTION_STRING", AZURITE_CONNECTION_STRING)
    # Make sure identity-based env doesn't leak in
    monkeypatch.delenv("AZURE_STORAGE_ACCOUNT", raising=False)
    monkeypatch.delenv("AZURE_AUTHORITY_HOST", raising=False)
    return AZURITE_CONNECTION_STRING


@pytest.fixture
def fresh_container(azurite_env):
    """Create a unique container per test and tear it down after.

    Returns the container name and the connected ``ContainerClient``.
    """
    service = BlobServiceClient.from_connection_string(AZURITE_CONNECTION_STRING)
    name = f"itest-{uuid.uuid4().hex[:12]}"
    container = service.create_container(name)
    try:
        yield name, container
    finally:
        try:
            container.delete_container()
        except Exception:
            pass  # best-effort cleanup
