import ipaddress

import pytest

from ai_qa_agent.web_policy import NetworkPolicy, normalize_origin


def _resolver(mapping):
    def resolve(host):
        if host not in mapping:
            raise OSError("no such host")
        return [ipaddress.ip_address(ip) for ip in mapping[host]]

    return resolve


@pytest.mark.parametrize(
    ("url", "origin"),
    [
        ("https://Shop.Example.com/path?q=1", "https://shop.example.com"),
        ("http://example.com:80/", "http://example.com"),
        ("https://example.com:443", "https://example.com"),
        ("http://127.0.0.1:8000/x", "http://127.0.0.1:8000"),
        ("http://[::1]:8000/", "http://[::1]:8000"),
    ],
)
def test_normalize_origin(url, origin):
    assert normalize_origin(url) == origin


@pytest.mark.parametrize(
    "bad", ["ftp://example.com", "https://u:p@example.com", "https://", "example.com"]
)
def test_normalize_origin_rejects_bad_input(bad):
    with pytest.raises(ValueError):
        normalize_origin(bad)


def test_allowed_origin_must_not_have_a_path():
    with pytest.raises(ValueError):
        NetworkPolicy(["https://example.com/app"])


def test_public_allowed_origin_passes_and_others_are_blocked():
    policy = NetworkPolicy(
        ["https://shop.example.com"], resolver=_resolver({"shop.example.com": ["93.184.215.14"]})
    )
    assert policy.check("https://shop.example.com/cart") is None
    assert "not in the allowed-origin list" in policy.check("https://evil.example.net/")
    assert "not in the allowed-origin list" in policy.check("http://shop.example.com/")
    assert "not in the allowed-origin list" in policy.check("https://shop.example.com:8443/")
    assert "scheme" in policy.check("file:///etc/passwd")
    assert "scheme" in policy.check("chrome-error://chromewebdata/")


def test_loopback_requires_opt_in():
    assert "loopback" in NetworkPolicy(["http://127.0.0.1:8000"]).check("http://127.0.0.1:8000/")
    assert "loopback" in NetworkPolicy(["http://localhost:8000"]).check("http://localhost:8000/")
    allowed = NetworkPolicy(["http://127.0.0.1:8000"], allow_localhost=True)
    assert allowed.check("http://127.0.0.1:8000/shop") is None
    # Opting in to loopback does not open other loopback origins.
    assert "not in the allowed-origin list" in allowed.check("http://localhost:8000/")


@pytest.mark.parametrize(
    "origin",
    [
        "http://169.254.169.254",
        "http://[fd00:ec2::254]",
        "http://100.100.100.200",
        "http://168.63.129.16",
        "http://metadata.google.internal",
    ],
)
def test_metadata_endpoints_are_blocked_even_when_allowed(origin):
    policy = NetworkPolicy([origin], allow_localhost=True)
    assert policy.check(origin + "/latest/meta-data/") == "cloud metadata endpoint"


@pytest.mark.parametrize(
    "ip",
    ["10.0.0.5", "172.16.3.4", "192.168.1.1", "100.64.0.1", "169.254.1.1", "0.0.0.0", "fc00::1"],
)
def test_private_and_internal_addresses_are_blocked(ip):
    host = f"[{ip}]" if ":" in ip else ip
    policy = NetworkPolicy([f"http://{host}"], allow_localhost=True)
    assert policy.check(f"http://{host}/") is not None


def test_hostname_resolving_to_private_address_is_blocked():
    policy = NetworkPolicy(
        ["https://intranet.example.com"],
        resolver=_resolver({"intranet.example.com": ["93.184.215.14", "10.1.2.3"]}),
    )
    assert "private" in policy.check("https://intranet.example.com/")


def test_ipv4_mapped_ipv6_is_unwrapped():
    policy = NetworkPolicy(["http://[::ffff:169.254.169.254]"])
    assert policy.check("http://[::ffff:169.254.169.254]/") == "cloud metadata endpoint"


def test_unresolvable_host_fails_closed():
    policy = NetworkPolicy(["https://nowhere.example"], resolver=_resolver({}))
    assert policy.check("https://nowhere.example/") == "host could not be resolved"


def test_invalid_urls_fail_closed():
    policy = NetworkPolicy(["https://example.com"], resolver=_resolver({}))
    assert policy.check("https://example.com:notaport/") == "invalid URL"
