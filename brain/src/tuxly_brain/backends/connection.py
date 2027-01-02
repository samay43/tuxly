"""Whether an online model can be reached.

Nothing about the user or the question is sent. Only used for a question that may go online.
"""

import asyncio
import threading
import urllib.error
import urllib.request
from http.client import HTTPException
from ssl import SSLCertVerificationError

# For each address that the name has, and for everything together. Looking up the name has no
# limit of its own.
CONNECT_TIMEOUT = 2.5
TOTAL_TIMEOUT = 6

NO_CONNECTION = "The online model can't be reached, because there is no connection to it."
SOMETHING_ELSE = (
    "The online model can't be reached, because something else answers in its place. This can be "
    "the sign-in page of a Wi-Fi network."
)


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):  # noqa: ANN002, ANN201
        return None


def _look(address: str) -> str | None:
    request = urllib.request.Request(address, method="HEAD", headers={"User-Agent": "tuxly"})
    try:
        # It uses the proxy of the environment, as the backends do.
        urllib.request.build_opener(_NoRedirects).open(request, timeout=CONNECT_TIMEOUT).close()
    except urllib.error.HTTPError as error:
        # Any answer will do. Its certificate was checked before.
        error.close()
    except (OSError, HTTPException) as error:
        if isinstance(getattr(error, "reason", error), SSLCertVerificationError):
            return SOMETHING_ELSE
        return NO_CONNECTION
    return None


async def why_unreachable(address: str) -> str | None:
    """A text for the user, or None if the address answers."""
    loop = asyncio.get_running_loop()
    answer: asyncio.Future[str | None] = loop.create_future()

    def finish(problem: str | None) -> None:
        if not answer.done():
            answer.set_result(problem)

    def look() -> None:
        problem = _look(address)
        if not loop.is_closed():
            loop.call_soon_threadsafe(finish, problem)

    # A thread of asyncio would hold up the end of the program while the name is looked up.
    threading.Thread(target=look, daemon=True).start()
    try:
        return await asyncio.wait_for(answer, TOTAL_TIMEOUT)
    except TimeoutError:
        return NO_CONNECTION
