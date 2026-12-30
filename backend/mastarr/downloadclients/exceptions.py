"""Download client exceptions.

Radarr src/NzbDrone.Core/Download/Clients/{DownloadClientException,DownloadClientAuthenticationException,
DownloadClientUnavailableException,DownloadClientRejectedReleaseException}.cs.
"""

from __future__ import annotations


class DownloadClientException(Exception):  # noqa: N818 - Radarr's name
    pass


class DownloadClientAuthenticationException(DownloadClientException):
    pass


class DownloadClientUnavailableException(DownloadClientException):
    pass


class DownloadClientRejectedReleaseException(DownloadClientException):
    pass


class GrabException(Exception):  # noqa: N818
    """A grab could not be sent; `message` is shown to the user."""

