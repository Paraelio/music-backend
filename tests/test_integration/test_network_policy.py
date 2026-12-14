"""Local TLS and network-failure policy for every HTTP client path.

The certificate and key below are a throwaway localhost fixture (not a
credential). Tests never contact the public internet.
"""

from __future__ import annotations

import os
import socket
import ssl
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import requests

from paraelio_backend.cli import _apply_ca_bundle
from paraelio_backend.config.settings import Settings, YtDlpSettings
from paraelio_backend.services.yt_dlp_options import apply_configured_yt_dlp_options

_CERT_PEM = """-----BEGIN CERTIFICATE-----
MIIC/jCCAeagAwIBAgIUHshkxF65mpAGEsMQHr9N2Nhjaa4wDQYJKoZIhvcNAQEL
BQAwFDESMBAGA1UEAwwJbG9jYWxob3N0MB4XDTI2MTIxNDE5MjMwOFoXDTM2MTIx
MTE5MjMwOFowFDESMBAGA1UEAwwJbG9jYWxob3N0MIIBIjANBgkqhkiG9w0BAQEF
AAOCAQ8AMIIBCgKCAQEAwyNXbKBPldTzoMy//l/2Q/SZz1W6EPsMjGlA5UjR6Ux7
lkOr7RAEyzLZCjeTBIu3YrCGDsvreaHiwOYk1MYnZOECLKSGMoAXr3kAvpM9oWsQ
lzGjDEA78CgWn3hoayK3+Zlzg7OXL3gDizHZa5d2VBUE7pEpPQtqQxk5CZHdkMhy
3HoTbUfL2Y7sifAcF9twIRruuyEbd+Iym3M4oghtP7BGKgteWttgqOMh5oe+BCjq
iVYvIn/a1/MjKCdCgYt5eCEChb0B8b2aqHNCyUgvMthKyFcsgjce6ilE3pKMOqec
W2WONcihp++LpByVOBiteTSnmR1ye8hiO8gnfogOnwIDAQABo0gwRjAdBgNVHQ4E
FgQUk0CSwJ4ro5s1Dwqo5tPE8xlmPw8wDwYDVR0TAQH/BAUwAwEB/zAUBgNVHREE
DTALgglsb2NhbGhvc3QwDQYJKoZIhvcNAQELBQADggEBADyJ8a5UQhS9WfzCfSLI
OD9NOn15N2HhPJRwNG+6GTGD7E8TY+LrVeXBxyd7KAgZ+wR38/+cfd4yRwzQhQH9
t7SDUU4ZEyJ7uvXuDL3zZbmWdK1iG61+WiZ2QwJRdi2dStGU9/c5mktglH3keC4I
HA5ahuRKNV3/4zqZDX3XASHqeXCaGXZV8dIiICnY0tklgO2gkARttFPpPmyF/nPm
sq+Oy8gUee+QgOt6g+5wwuA2O07arCbjFJj1JO4rk9NytBgAb3kBolSAhtWfSd4E
wsLH66A9Koump8njvG95yZsg3RaS+jVK8WpdfGFp752x3zxzwaPtj5Z9B6vvkB4h
w6E=
-----END CERTIFICATE-----
"""

_KEY_PEM = """-----BEGIN PRIVATE KEY-----
MIIEvgIBADANBgkqhkiG9w0BAQEFAASCBKgwggSkAgEAAoIBAQDDI1dsoE+V1POg
zL/+X/ZD9JnPVboQ+wyMaUDlSNHpTHuWQ6vtEATLMtkKN5MEi7disIYOy+t5oeLA
5iTUxidk4QIspIYygBeveQC+kz2haxCXMaMMQDvwKBafeGhrIrf5mXODs5cveAOL
Mdlrl3ZUFQTukSk9C2pDGTkJkd2QyHLcehNtR8vZjuyJ8BwX23AhGu67IRt34jKb
cziiCG0/sEYqC15a22Co4yHmh74EKOqJVi8if9rX8yMoJ0KBi3l4IQKFvQHxvZqo
c0LJSC8y2ErIVyyCNx7qKUTekow6p5xbZY41yKGn74ukHJU4GK15NKeZHXJ7yGI7
yCd+iA6fAgMBAAECggEAHPU6LIsPtGbxLowj875O39/FEYEhxxJSVuXptPzc9bed
YXuyYFAvve3SSpNbtGF9ed5DTp/RVnABI+ojThYH048WkQRrS8Q5f5c/1ogoLbOj
NyStEwzXODjivpCSQk/ZKGeuvj0g8vDm6bmgj7he3XRvEm4lRgNTJhjwn2xvimQK
PLmBC3vStixHFbSrJjOh1rktjO56X2xrY3drLhZ7+L6Eb17A5ApRpmeEq4/U2q+Q
Fe0WxQih+NXw3kX4p9s8L+bryJAaKqUaLpOa6UXjND10gUIJ2fRCstzY9E31pu4x
Pe3d9sOe/nnblruflOfQs2ZncHj7pm8tIRDwiWmT1QKBgQDtz03qw7wSoZgeFTWY
mSK0EdcR9ga766YrneF23sQa+/A0XIrLl8ndao1+VHW0YvhNLCLy6bOBatjduPI5
yuY8oR73pEC84MUasvF4UPsi9ma5rY3wuPKonKY1r+341MZl6shmnvk5oEzcoS15
QCFM7VoM+eWyNg53lp1edC0tuwKBgQDSEHTayY64GZnvB9NTlAW2vwvyMZB5emSs
nXHIxw2RoVPGGh9Kmqhjd17+oaCGGGuLM6iW1YMbTkf89nhG4PLcmdubUCYBNqGW
WtP/HkUcte5hxWUB7e6KkWIpMrLleX5/oGZNHyHoWYdirHV25izLw/voABY53yAg
GZOqMb5ibQKBgQCdcVs3q6EPgLbSa95RCkmkiA8o0AbDUY9xXxSPe4rABr6QHBi0
E+lM0yecVNScuc2EYk09H6Z9bzznBnQv+PoXd+ClubQ2mGVGeORPcOXjzthR4+qO
ThQxt4x/DNvzmwNDJH7LGkMMeOmKRJdzqBaj9Jxi7Ou64fkQCcJkb2wd0wKBgQCN
fzpHWbeB+PTAlwPZa37Bz0SLuqk3uqLvxworFTHlo8bbTSNAzJaakYDyggqv6Okg
Fgb8uwuaLAu/sIHqNIJC6HyNzNocvSDxN3NPiKNDKKVPRHi6aPviaPW3DIiGnGUC
MRhX4J2ldhEE/WgOVBNemkAn0U8nYk2wcaoO3X0BrQKBgGmNT/M+vA6xxo3s98YY
I3N6BhEnu7Oj6aebezTCYkB504G+DZbhTyhR2k7Vsde7PEUKbGXWc8FeiRHJXnLd
Pf/HmnRUzwXb4RcFAsfo5veKIivtYoNeUBWv/QlN4m+J55HYVv/W39Pe6uk+Hwi8
2T7EshOyTenF7SFZmtFvJEC/
-----END PRIVATE KEY-----
"""


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - stdlib API
        if self.path == "/slow":
            time.sleep(0.5)
        body = b"ok"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass

    def log_message(self, *_args: object) -> None:
        pass


@contextmanager
def _local_https(tmp_path: Path):
    cert = tmp_path / "cert.pem"
    key = tmp_path / "key.pem"
    cert.write_text(_CERT_PEM, encoding="utf-8")
    key.write_text(_KEY_PEM, encoding="utf-8")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(str(cert), str(key))
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1], cert
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def no_proxy(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "*")
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.delenv("https_proxy", raising=False)


def test_configured_ca_bundle_trusts_the_local_certificate(
    tmp_path, monkeypatch, no_proxy
):
    with _local_https(tmp_path) as (port, cert):
        settings = Settings()
        settings.yt_dlp.ca_bundle = str(cert)
        monkeypatch.delenv("SSL_CERT_FILE", raising=False)
        monkeypatch.delenv("REQUESTS_CA_BUNDLE", raising=False)

        _apply_ca_bundle(settings)

        assert Path(os.environ["SSL_CERT_FILE"]).is_absolute()
        assert Path(os.environ["REQUESTS_CA_BUNDLE"]).is_absolute()
        response = requests.get(f"https://localhost:{port}/", timeout=2)
        assert response.content == b"ok"


def test_untrusted_local_certificate_is_rejected(tmp_path, monkeypatch, no_proxy):
    with _local_https(tmp_path) as (port, _cert):
        monkeypatch.delenv("SSL_CERT_FILE", raising=False)
        monkeypatch.delenv("REQUESTS_CA_BUNDLE", raising=False)

        with pytest.raises(requests.exceptions.SSLError):
            requests.get(f"https://localhost:{port}/", timeout=2)


def test_environment_ca_override_takes_precedence(tmp_path, monkeypatch):
    settings = Settings()
    settings.yt_dlp.ca_bundle = str(tmp_path / "configured.pem")
    monkeypatch.setenv("SSL_CERT_FILE", "/env/ssl.pem")
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", "/env/requests.pem")

    _apply_ca_bundle(settings)

    assert os.environ["SSL_CERT_FILE"] == "/env/ssl.pem"
    assert os.environ["REQUESTS_CA_BUNDLE"] == "/env/requests.pem"


def test_wrong_hostname_is_rejected_with_a_trusted_certificate(tmp_path):
    with _local_https(tmp_path) as (port, cert):
        context = ssl.create_default_context(cafile=str(cert))
        with socket.create_connection(("127.0.0.1", port), timeout=2) as raw:
            with pytest.raises(ssl.SSLCertVerificationError):
                context.wrap_socket(raw, server_hostname="wrong.example")


def test_slow_response_is_bounded_by_the_client_timeout(tmp_path, no_proxy):
    with _local_https(tmp_path) as (port, cert):
        start = time.monotonic()
        with pytest.raises(requests.exceptions.Timeout):
            requests.get(
                f"https://localhost:{port}/slow", timeout=0.1, verify=str(cert)
            )
        assert time.monotonic() - start < 2


def test_connection_refused_is_a_connection_error(monkeypatch, no_proxy):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    with pytest.raises(requests.exceptions.ConnectionError):
        requests.get(f"https://127.0.0.1:{port}/", timeout=1)


def test_yt_dlp_cafile_option_is_usable_by_ssl(tmp_path):
    cert = tmp_path / "cert.pem"
    cert.write_text(_CERT_PEM, encoding="utf-8")
    settings = YtDlpSettings(ca_bundle=str(cert))

    opts = apply_configured_yt_dlp_options({}, settings)

    assert opts["cafile"] == str(cert)
    assert "no-certifi" in opts["compat_opts"]
    ssl.create_default_context(cafile=opts["cafile"])
