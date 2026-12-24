"""Reaches the few web addresses that Tuxly may use. Everything else is refused."""

import json
import re
import urllib.error
import urllib.request
from collections.abc import Collection
from http.client import HTTPException, HTTPResponse
from typing import Any
from urllib.parse import SplitResult, urlsplit

from .base import ToolFailed, ToolInputError, ToolRefused

CODE_HOSTS = ("github.com", "gitlab.com", "codeberg.org")
TIMEOUT = 30
MAX_JSON_BYTES = 5_000_000


def check_url(url: Any, hosts: Collection[str]) -> SplitResult:
    if not isinstance(url, str) or not re.fullmatch(r"[!-~]{1,2000}", url) or "\\" in url:
        raise ToolInputError("the address must be a complete web address")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise ToolInputError("the address is not valid") from None
    if parts.scheme != "https":
        raise ToolRefused("only https:// addresses can be used, because others are not protected.")
    if parts.username is not None or parts.password is not None:
        raise ToolRefused("addresses with a user name, password or token in them are not used.")
    if parts.hostname not in hosts or port not in (None, 443):
        raise ToolRefused(
            f"{parts.hostname} is not on the list. Allowed: {', '.join(sorted(hosts))}."
        )
    return parts


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    """A listed website must not be able to send us to one that isn't."""

    def __init__(self, hosts: Collection[str]) -> None:
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201
        check_url(newurl, self.hosts)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_url(url: str | urllib.request.Request, hosts: Collection[str]) -> HTTPResponse:
    request = url if isinstance(url, urllib.request.Request) else urllib.request.Request(url)
    request.add_header("User-Agent", "tuxly")
    url = request.full_url
    check_url(url, hosts)
    opener = urllib.request.build_opener(_CheckedRedirects(hosts))
    try:
        return opener.open(request, timeout=TIMEOUT)
    except urllib.error.HTTPError as error:
        error.close()
        raise ToolFailed(f"{urlsplit(url).hostname} answered with error {error.code}.") from None
    except (OSError, HTTPException) as error:
        raise ToolFailed(f"Could not reach {urlsplit(url).hostname}: {error}") from None


def get_json(url: str | urllib.request.Request, host: str) -> Any:
    with open_url(url, (host,)) as response:
        try:
            return json.loads(response.read(MAX_JSON_BYTES))
        except (OSError, HTTPException, ValueError) as error:
            raise ToolFailed(f"{host} gave no clear answer: {error}") from None
