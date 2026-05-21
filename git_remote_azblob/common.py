# SPDX-FileCopyrightText: 2023-present Amazon.com, Inc. or its affiliates
# SPDX-FileCopyrightText: 2026 Avient Corporation
#
# SPDX-License-Identifier: Apache-2.0

import re

from .enums import UriScheme

# Azure container name rules: 3-63 chars, lowercase letters + digits + hyphens,
# must start and end with a letter or digit. We enforce length + character set
# here; finer rules (e.g., consecutive hyphens) are left to the SDK at call time.
_URL_PATTERN = re.compile(
    r"^(azblob|azblob\+zip)://"             # scheme
    r"([a-z0-9][a-z0-9\-]{1,61}[a-z0-9])"   # container (3-63 chars)
    r"(?:/(.+?))?/?$"                       # optional prefix
)


def parse_git_url(url):
    """Parse an ``azblob://[container]/[prefix]`` git remote URL.

    The URL form is:
        ``azblob://<container>/<prefix>``
        ``azblob+zip://<container>/<prefix>``

    where ``<prefix>`` may be a multi-segment path like ``org/repo`` or
    ``team/project/component``. The storage account name is NOT in the URL;
    it is read from the ``AZURE_STORAGE_ACCOUNT`` environment variable by the
    blob client factory.

    Returns:
        ``(UriScheme, container, prefix)`` on success.
        ``(None, None, None)`` when ``url`` is ``None`` or does not match
        the scheme.
        ``prefix`` is ``None`` when not present; otherwise leading/trailing
        slashes are stripped.
    """
    if url is None:
        return None, None, None
    m = _URL_PATTERN.match(url)
    if m is None:
        return None, None, None
    scheme_str, container, prefix = m.groups()
    scheme = UriScheme.AZBLOB if scheme_str == "azblob" else UriScheme.AZBLOB_ZIP
    if prefix is not None:
        prefix = prefix.strip("/") or None
    return scheme, container, prefix
