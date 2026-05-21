# SPDX-FileCopyrightText: 2023-present Amazon.com, Inc. or its affiliates
# SPDX-FileCopyrightText: 2026 Avient Corporation
#
# SPDX-License-Identifier: Apache-2.0

from enum import Enum


class UriScheme(Enum):
    AZBLOB = "azblob"
    AZBLOB_ZIP = "azblob+zip"
