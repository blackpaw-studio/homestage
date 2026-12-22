"""Credentials embedded in a source URL must never reach logs or status."""

import pytest

from director.redact import mask_url, redact_urls


def test_userinfo_and_query_are_masked_but_host_and_path_stay():
    out = redact_urls("Error opening http://user:pa55@cam.example:8080/live/index.m3u8?token=SECRET&x=1: 403")
    assert "pa55" not in out and "user" not in out and "SECRET" not in out and "x=1" not in out
    assert out == "Error opening http://***@cam.example:8080/live/index.m3u8?***: 403"


def test_https_without_credentials_keeps_everything_but_the_query():
    assert redact_urls("open https://cam.example/a/b.m3u8?sig=abc") == "open https://cam.example/a/b.m3u8?***"
    assert redact_urls("open https://cam.example/a/b.m3u8") == "open https://cam.example/a/b.m3u8"


def test_fragment_is_dropped_and_quotes_survive():
    assert redact_urls("('http://u:p@h/p?q=1#frag')") == "('http://***@h/p?***')"


def test_every_url_in_the_string_is_masked_and_other_text_is_untouched():
    out = redact_urls("a http://u:p@h1/x?t=1 b https://h2/y?s=2 c")
    assert out == "a http://***@h1/x?*** b https://h2/y?*** c"
    assert redact_urls("no urls here: 12:34 user@example.com") == "no urls here: 12:34 user@example.com"


def test_password_containing_at_sign_is_fully_masked():
    assert redact_urls("http://user:p@ss@host/x") == "http://***@host/x"


@pytest.mark.parametrize("scheme", ["HTTP", "Https"])
def test_scheme_is_case_insensitive(scheme):
    assert "SECRET" not in redact_urls(f"{scheme}://u:SECRET@h/x")


def test_bracketed_ipv6_host_with_port_keeps_host_and_masks_credentials():
    out = redact_urls("open http://user:pass@[::1]:8080/cam?token=SECRET failed")
    assert out == "open http://***@[::1]:8080/cam?*** failed"
    assert redact_urls("http://[2001:db8::1]/cam?token=SECRET") == "http://[2001:db8::1]/cam?***"


@pytest.mark.parametrize("scheme", ["rtsp", "rtsps", "RTSP"])
def test_rtsp_credentials_are_masked(scheme):
    out = redact_urls(f"Error opening {scheme}://u:p4ss@cam.lan:554/x?token=SECRET: 401")
    assert out == f"Error opening {scheme}://***@cam.lan:554/x?***: 401"


@pytest.mark.parametrize("password", ["pa)ss", "pa'ss", 'pa"ss', "pa]ss", "pa>ss", "pa<ss", "pa,ss", "pa;ss",
                                      "p(a)ss", "pa:ss", "pa!ss", "pa)@ss"])
def test_punctuation_in_the_password_never_leaks(password):
    out = redact_urls(f"Error opening rtsp://user:{password}@cam.lan:554/x?t=SECRET: 401")
    assert "user" not in out and password not in out and "ss" not in out and "SECRET" not in out
    assert out.startswith("Error opening rtsp://***@cam.lan:554/x")


def test_a_tile_key_is_masked_wherever_it_sits_in_the_url():
    from director.redact import redact_tile_url

    key = "k3y/+=secret"
    in_path = f"https://tiles.example/{key}/3/4/5.png"
    encoded = "https://tiles.example/3/4/5.png?key=k3y%2F%2B%3Dsecret"
    for url in (in_path, encoded, f"fetch {in_path} failed"):
        out = redact_tile_url(url, key)
        assert "secret" not in out and "k3y" not in out
    assert redact_tile_url("https://tiles.example/3/4/5.png", None) == "https://tiles.example/3/4/5.png"


@pytest.mark.parametrize(("url", "masked"), [
    ("https://cam.lan/a.m3u8", "https://cam.lan/a.m3u8"),
    ("https://cam.lan/a.m3u8?channel=1&res=hd", "https://cam.lan/a.m3u8?channel=1&res=hd"),
    ("rtsp://admin@cam.lan/x", "rtsp://***@cam.lan/x"),
    ("rtsp://admin:p@ss@cam.lan/x", "rtsp://***@cam.lan/x"),
    ("http://cam.lan/s?user=admin&password=pw&channel=0", "http://cam.lan/s?user=admin&password=***&channel=0"),
    ("https://cam.lan/s?X-Amz-Signature=abc&api_key=k&authSig=z#t",
     "https://cam.lan/s?X-Amz-Signature=***&api_key=***&authSig=***#t"),
    ("https://cam.lan/s?token=&pwd", "https://cam.lan/s?token=&pwd"),
])
def test_mask_url_hides_only_the_secret_parts(url, masked):
    assert mask_url(url) == masked
