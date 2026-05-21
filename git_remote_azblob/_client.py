# SPDX-FileCopyrightText: 2026 Avient Corporation
#
# SPDX-License-Identifier: Apache-2.0

"""Azure Blob Storage client factory.

Wraps `azure.identity.DefaultAzureCredential` and `BlobServiceClient` with
sovereign-cloud awareness so the rest of the package never needs to think
about commercial vs. GCC High endpoints.

Environment inputs:
    AZURE_STORAGE_ACCOUNT          Storage account name (required, no default).
    AZURE_STORAGE_ENDPOINT_SUFFIX  Explicit endpoint suffix override
                                   (e.g. "blob.core.usgovcloudapi.net").
                                   When unset, derived from AZURE_AUTHORITY_HOST.
    AZURE_AUTHORITY_HOST           Entra ID authority used by DefaultAzureCredential.
                                   When this points at the US gov authority
                                   (login.microsoftonline.us), the endpoint suffix
                                   defaults to the gov blob endpoint.
"""

import os

from azure.identity import DefaultAzureCredential
from azure.storage.blob import BlobServiceClient, ContainerClient

COMMERCIAL_ENDPOINT_SUFFIX = "blob.core.windows.net"
GOV_ENDPOINT_SUFFIX = "blob.core.usgovcloudapi.net"
GOV_AUTHORITY_PREFIX = "https://login.microsoftonline.us"


class StorageAccountNotConfiguredError(RuntimeError):
    """Raised when no storage account name can be resolved."""


def _endpoint_suffix() -> str:
    explicit = os.environ.get("AZURE_STORAGE_ENDPOINT_SUFFIX")
    if explicit:
        return explicit.lstrip(".")
    authority = os.environ.get("AZURE_AUTHORITY_HOST", "")
    if authority.rstrip("/").startswith(GOV_AUTHORITY_PREFIX):
        return GOV_ENDPOINT_SUFFIX
    return COMMERCIAL_ENDPOINT_SUFFIX


def _account_url(account: str) -> str:
    return f"https://{account}.{_endpoint_suffix()}"


def _resolve_account(account: str | None) -> str:
    if account:
        return account
    env_account = os.environ.get("AZURE_STORAGE_ACCOUNT")
    if env_account:
        return env_account
    raise StorageAccountNotConfiguredError(
        "Azure storage account is not configured. Set the AZURE_STORAGE_ACCOUNT "
        "environment variable or pass `account=` explicitly."
    )


def build_blob_service_client(account: str | None = None) -> BlobServiceClient:
    """Construct a BlobServiceClient using DefaultAzureCredential."""
    resolved = _resolve_account(account)
    credential = DefaultAzureCredential()
    return BlobServiceClient(account_url=_account_url(resolved), credential=credential)


def build_container_client(
    container: str, account: str | None = None
) -> ContainerClient:
    """Construct a ContainerClient for the given container.

    Convenience over `build_blob_service_client().get_container_client(...)`.
    """
    return build_blob_service_client(account).get_container_client(container)
