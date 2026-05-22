# SPDX-FileCopyrightText: 2026 Avient Corporation
#
# SPDX-License-Identifier: Apache-2.0

"""Shared pytest fixtures for the git-remote-azblob test suite.

The fixtures here mirror the upstream ``boto3.Session.client`` patching pattern
but adapted for the Azure SDK's hierarchical client model:

- ``boto3.client("s3")`` is one flat client with ``list_objects_v2`` /
  ``put_object`` / ``delete_object`` / ``download_file`` / etc. all directly
  on it.
- ``azure-storage-blob`` is hierarchical: a ``ContainerClient`` exposes
  ``list_blobs`` plus a ``get_blob_client(name)`` that returns a per-blob
  ``BlobClient`` with ``upload_blob`` / ``download_blob`` / ``delete_blob`` /
  ``get_blob_properties``.

The ``container_mock`` fixture below builds a ``MagicMock`` that mimics
``ContainerClient`` and lazily creates per-blob ``BlobClient`` mocks on demand.
Tests can then inspect ``container_mock._blob_clients[name]`` to assert on
the per-blob calls.
"""

from __future__ import annotations

import datetime
from io import BytesIO
from typing import Iterable
from unittest.mock import MagicMock

import pytest


# --- shared test constants --------------------------------------------------

SHA1 = "c105d19ba64965d2c9d3d3246e7269059ef8bb8a"
SHA2 = "c105d19ba64965d2c9d3d3246e7269059ef8bb8b"
SHA3 = "c105d19ba64965d2c9d3d3246e7269059ef8bb8c"
INVALID_SHA = "z45"
BUNDLE_SUFFIX = ".bundle"
ARCHIVE_SUFFIX = ".zip"
MOCK_BUNDLE_CONTENT = b"MOCK_BUNDLE_CONTENT"
MOCK_ARCHIVE_CONTENT = b"MOCK_ARCHIVE_CONTENT"
BRANCH = "pytest"
PREFIX = "test_prefix"
CONTAINER = "test-container"


# --- helpers ----------------------------------------------------------------


def make_blob_props(name: str, last_modified: datetime.datetime | None = None):
    """Build a ``BlobProperties``-like mock with ``.name`` and ``.last_modified``.

    ``azure.storage.blob.ContainerClient.list_blobs`` yields ``BlobProperties``
    objects; tests only need the two attributes our backend reads.
    """
    props = MagicMock(spec_set=["name", "last_modified", "size", "creation_time"])
    props.name = name
    props.last_modified = last_modified or datetime.datetime.now(datetime.timezone.utc)
    props.size = 0
    props.creation_time = props.last_modified
    return props


def make_list_blobs(
    *,
    branch: str = BRANCH,
    prefix: str = PREFIX,
    shas: Iterable[str] = (SHA1,),
    protected: bool = False,
    include_head: bool = True,
    extra: Iterable[str] = (),
):
    """Return a ``list_blobs`` ``side_effect`` callable.

    The returned callable honors ``name_starts_with`` filtering so tests
    behave like real Azure SDK pagination would.
    """
    names: list[str] = []
    for sha in shas:
        names.append(f"{prefix}/refs/heads/{branch}/{sha}.bundle")
    if protected:
        names.append(f"{prefix}/refs/heads/{branch}/PROTECTED#")
    if include_head:
        names.append(f"{prefix}/HEAD")
    names.extend(extra)

    def side_effect(name_starts_with: str | None = None, **_kwargs):
        for n in names:
            if name_starts_with is None or n.startswith(name_starts_with):
                yield make_blob_props(n)

    return side_effect


# --- fixtures ---------------------------------------------------------------


@pytest.fixture
def container_mock():
    """A ``ContainerClient`` mock with on-demand per-blob ``BlobClient`` mocks.

    Usage in tests:

        container_mock.list_blobs.side_effect = make_list_blobs(shas=[SHA1])
        # exercise the code
        bc = container_mock._blob_clients["test_prefix/HEAD"]
        bc.upload_blob.assert_called_once()
    """
    container = MagicMock(name="ContainerClient")
    container._blob_clients: dict[str, MagicMock] = {}

    def get_blob_client(name: str):
        if name not in container._blob_clients:
            blob = MagicMock(name=f"BlobClient[{name}]")
            # Sensible defaults so tests that don't override don't blow up
            blob.download_blob.return_value.readall.return_value = b""
            blob.download_blob.return_value.readinto = MagicMock(return_value=None)
            blob.upload_blob.return_value = None
            blob.delete_blob.return_value = None
            container._blob_clients[name] = blob
        return container._blob_clients[name]

    container.get_blob_client.side_effect = get_blob_client
    container.list_blobs.return_value = iter([])
    return container


@pytest.fixture
def head_returns(container_mock):
    """Helper to wire up ``<prefix>/HEAD`` download content.

    Returns a callable: ``head_returns(b"refs/heads/main")``.
    """

    def _set(content: bytes, head_key: str = f"{PREFIX}/HEAD"):
        bc = container_mock.get_blob_client(head_key)
        downloader = MagicMock()
        downloader.readall.return_value = content
        downloader.read.return_value = content
        bc.download_blob.return_value = downloader
        # Default: head_object equivalent (used to probe existence) succeeds
        bc.get_blob_properties.return_value = make_blob_props(head_key)

    return _set


@pytest.fixture
def head_missing(container_mock):
    """Helper to make ``<prefix>/HEAD`` raise ResourceNotFoundError on read."""
    from azure.core.exceptions import ResourceNotFoundError

    def _set(head_key: str = f"{PREFIX}/HEAD"):
        bc = container_mock.get_blob_client(head_key)
        bc.download_blob.side_effect = ResourceNotFoundError("HEAD not found")
        bc.get_blob_properties.side_effect = ResourceNotFoundError("HEAD not found")

    return _set
