from deals.link_verifier import check_region_match, extract_title, is_soft_404, verify_link


def test_extract_title():
    html = "<html><head><title> Hetzner Online - Server Matrix </title></head><body>Hello</body></html>"
    assert extract_title(html) == "Hetzner Online - Server Matrix"


def test_is_soft_404():
    # Detects common 404 phrases in titles
    assert is_soft_404("404 Not Found") is True
    assert is_soft_404("Page Not Found | Provider") is True
    assert is_soft_404("Server Error in '/' Application.") is True
    assert is_soft_404("Access Denied - Cloudflare") is True
    assert is_soft_404("Hetzner AX41 Dedicated Server") is False


def test_check_region_match():
    # When target region is North America, disallow APAC or Europe redirects
    html_apac = "<div>Server details: Location Asia Pacific (Singapore)</div>"
    html_na = "<div>Server details: Datacenter Beauharnois, Canada (BHS)</div>"

    assert check_region_match(html_apac, target_region="NA")[0] is False
    assert check_region_match(html_na, target_region="NA")[0] is True


def test_verify_link_mock_200():
    # Validates structure returned by verify_link
    result = verify_link("https://www.hetzner.com/dedicated-rootserver/matrix-ax/", target_region="NA")
    assert isinstance(result, dict)
    assert "is_valid" in result
    assert "status_code" in result
    assert "final_url" in result
    assert "title" in result
