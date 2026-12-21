import requests

from . import config

_session = requests.Session()
_session.headers["User-Agent"] = config.USER_AGENT


def get(url: str, **kwargs) -> requests.Response:
    kwargs.setdefault("timeout", config.HTTP_TIMEOUT)
    resp = _session.get(url, **kwargs)
    resp.raise_for_status()
    return resp


def link_works(url: str) -> bool:
    """True if the URL loads (2xx/3xx). Some sites reject HEAD, so fall back to GET."""
    try:
        r = _session.head(url, timeout=config.HTTP_TIMEOUT, allow_redirects=True)
        if r.status_code < 400:
            return True
        r = _session.get(url, timeout=config.HTTP_TIMEOUT, allow_redirects=True, stream=True)
        r.close()
        return r.status_code < 400
    except requests.RequestException:
        return False
