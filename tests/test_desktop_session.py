from http.client import HTTPConnection
from urllib.parse import urlsplit

from flask import Flask


def test_launcher_directly_opens_loopback_login():
    from scripts.desktop import serve

    site = Flask('direct-login')
    site.config['LOCAL_ACCOUNT_MODE'] = True
    site.add_url_rule('/login', view_func=lambda: 'ready')
    observed = []

    def browser(url):
        parsed = urlsplit(url)
        assert parsed.hostname == '127.0.0.1'
        assert parsed.port and parsed.path == '/login'
        assert not parsed.fragment and not parsed.query
        client = HTTPConnection(parsed.hostname, parsed.port, timeout=3)
        try:
            client.request('GET', parsed.path)
            response = client.getresponse()
            observed.append((response.status, response.read()))
        finally:
            client.close()

    serve(site, '/login', opener=browser, once=True)
    assert observed == [(200, b'ready')]
