# SPDX-FileCopyrightText: 2023-present Amazon.com, Inc. or its affiliates
# SPDX-FileCopyrightText: 2026 Avient Corporation
#
# SPDX-License-Identifier: Apache-2.0

from git_remote_azblob import parse_git_url, UriScheme


def test_parse_url_trailing_slash():
    url = "azblob://repos/path/to/"
    uri_scheme, container, prefix = parse_git_url(url)
    assert uri_scheme == UriScheme.AZBLOB
    assert container == "repos"
    assert prefix == "path/to"


def test_parse_url_no_trailing_slash():
    url = "azblob://repos/path/to"
    uri_scheme, container, prefix = parse_git_url(url)
    assert uri_scheme == UriScheme.AZBLOB
    assert container == "repos"
    assert prefix == "path/to"


def test_parse_url_org_repo_pattern():
    """GitHub-style <org>/<repo> prefix (two segments)."""
    url = "azblob://repos/infosec/security-tools"
    uri_scheme, container, prefix = parse_git_url(url)
    assert uri_scheme == UriScheme.AZBLOB
    assert container == "repos"
    assert prefix == "infosec/security-tools"


def test_parse_url_deep_prefix():
    """Multi-segment prefix beyond org/repo (team/project/component)."""
    url = "azblob://repos/team-a/project-b/component-c"
    uri_scheme, container, prefix = parse_git_url(url)
    assert uri_scheme == UriScheme.AZBLOB
    assert container == "repos"
    assert prefix == "team-a/project-b/component-c"


def test_parse_url_no_prefix_trailing_slash():
    url = "azblob://repos/"
    uri_scheme, container, prefix = parse_git_url(url)
    assert uri_scheme == UriScheme.AZBLOB
    assert container == "repos"
    assert prefix is None


def test_parse_url_no_prefix():
    url = "azblob://repos"
    uri_scheme, container, prefix = parse_git_url(url)
    assert uri_scheme == UriScheme.AZBLOB
    assert container == "repos"
    assert prefix is None


def test_parse_url_min_length_container():
    """3-char container (Azure minimum)."""
    url = "azblob://abc/path"
    uri_scheme, container, prefix = parse_git_url(url)
    assert uri_scheme == UriScheme.AZBLOB
    assert container == "abc"
    assert prefix == "path"


def test_parse_url_invalid_short_container():
    """2-char container is below Azure minimum and must be rejected."""
    url = "azblob://ab/path"
    uri_scheme, container, prefix = parse_git_url(url)
    assert uri_scheme is None
    assert container is None
    assert prefix is None


def test_parse_url_invalid_uppercase_container():
    """Azure container names must be lowercase."""
    url = "azblob://Repos/path"
    uri_scheme, container, prefix = parse_git_url(url)
    assert uri_scheme is None
    assert container is None
    assert prefix is None


def test_parse_url_invalid_container_with_period():
    """Azure container names cannot contain periods (unlike S3 buckets)."""
    url = "azblob://re.pos/path"
    uri_scheme, container, prefix = parse_git_url(url)
    assert uri_scheme is None
    assert container is None
    assert prefix is None


def test_parse_url_rejects_s3_scheme():
    """The s3:// scheme is no longer supported."""
    url = "s3://repos/path"
    uri_scheme, container, prefix = parse_git_url(url)
    assert uri_scheme is None
    assert container is None
    assert prefix is None


def test_parse_url_rejects_az_scheme():
    """We use azblob://, not the shorter az:// (which collides with the Azure CLI)."""
    url = "az://repos/path"
    uri_scheme, container, prefix = parse_git_url(url)
    assert uri_scheme is None
    assert container is None
    assert prefix is None


def test_parse_url_rejects_unknown_scheme():
    url = "s4://repos/path"
    uri_scheme, container, prefix = parse_git_url(url)
    assert uri_scheme is None
    assert container is None
    assert prefix is None


def test_parse_url_none():
    uri_scheme, container, prefix = parse_git_url(None)
    assert uri_scheme is None
    assert container is None
    assert prefix is None


def test_parse_url_azblob_zip_scheme():
    url = "azblob+zip://repos/path/to"
    uri_scheme, container, prefix = parse_git_url(url)
    assert uri_scheme == UriScheme.AZBLOB_ZIP
    assert container == "repos"
    assert prefix == "path/to"


def test_parse_url_azblob_zip_with_org_repo():
    url = "azblob+zip://repos/infosec/release-pipeline"
    uri_scheme, container, prefix = parse_git_url(url)
    assert uri_scheme == UriScheme.AZBLOB_ZIP
    assert container == "repos"
    assert prefix == "infosec/release-pipeline"


def test_parse_url_rejects_invalid_zip_variant():
    """azblob+foo:// is not a supported variant."""
    url = "azblob+foo://repos/path"
    uri_scheme, container, prefix = parse_git_url(url)
    assert uri_scheme is None
    assert container is None
    assert prefix is None
