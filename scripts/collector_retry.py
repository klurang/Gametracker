"""Run a collector with bounded retries for individual transient network requests."""
import runpy
import sys
import time
import urllib.request
from urllib.error import HTTPError, URLError
from pathlib import Path

DELAYS = (10, 30, 60)
TRANSIENT = {408, 429, 500, 502, 503, 504}

class Retry:
    def __init__(self, budget=100, sleep=time.sleep):
        self.budget = budget
        self.sleep = sleep
        self.used = {}

    def wait(self, key, reason, retry_after=None):
        n = self.used.get(key, 0)
        if n >= len(DELAYS):
            return False
        delay = DELAYS[n]
        if retry_after:
            try:
                delay = max(delay, int(retry_after))
            except (ValueError, TypeError):
                # Do not retry earlier than an unparsed server deadline.
                return False
        if delay > self.budget:
            return False
        self.used[key] = n + 1
        self.budget -= delay
        print(f'Network retry {n+1}/3 in {delay}s: {key} ({reason})', flush=True)
        self.sleep(delay)
        return True

    def urlopen(self, original, url, *args, **kwargs):
        key = getattr(url, 'full_url', str(url))
        if getattr(url, 'get_method', lambda: 'GET')() not in ('GET', 'HEAD') or kwargs.get('data') is not None or (args and args[0] is not None):
            return original(url, *args, **kwargs)
        while True:
            try:
                return original(url, *args, **kwargs)
            except HTTPError as exc:
                if exc.code not in TRANSIENT:
                    raise
                if not self.wait(key, f'HTTP {exc.code}', exc.headers.get('Retry-After') if exc.headers else None):
                    raise
                exc.close()
            except (URLError, TimeoutError, ConnectionError) as exc:
                if not self.wait(key, type(exc).__name__):
                    raise

    def goto(self, original, page, url, *args, **kwargs):
        from playwright.sync_api import Error, TimeoutError as BrowserTimeout
        while True:
            try:
                response = original(page, url, *args, **kwargs)
            except Error as exc:
                if not isinstance(exc, BrowserTimeout) and not any(x in str(exc) for x in ('ERR_CONNECTION_RESET', 'ERR_CONNECTION_TIMED_OUT', 'ERR_TIMED_OUT', 'ERR_NAME_NOT_RESOLVED', 'ERR_CONNECTION_CLOSED')):
                    raise
                if not self.wait(url, type(exc).__name__):
                    raise
                continue
            if response is None or response.status not in TRANSIENT:
                return response
            if not self.wait(url, f'HTTP {response.status}', response.headers.get('retry-after')):
                return response  # Existing collector handles the final response.


def main():
    script = Path(__file__).with_name(sys.argv[1])
    if not script.is_file() or not script.name.startswith('collect_'):
        raise SystemExit('Invalid collector')
    # Silver has its own 300-second safety deadline and RSS fallback.
    retry = Retry(budget=40 if script.name == 'collect_silver.py' else 100)
    original = urllib.request.urlopen
    urllib.request.urlopen = lambda url, *a, **kw: retry.urlopen(original, url, *a, **kw)
    if script.name in ('collect_news.py', 'collect_silver.py'):
        try:
            from playwright.sync_api import Page
        except ImportError:
            pass
        else:
            goto = Page.goto
            Page.goto = lambda page, url, *a, **kw: retry.goto(goto, page, url, *a, **kw)
    sys.argv = [str(script), *sys.argv[2:]]
    runpy.run_path(str(script), run_name='__main__')

if __name__ == '__main__':
    main()
