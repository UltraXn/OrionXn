import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from deals.ebay import build_ebay_deal_url, is_valid_genuine_listing


def test_ebay_url_builder():
    url = build_ebay_deal_url("Ryzen 9 9950X", max_price=450.0)
    print("Built eBay URL:", url)
    assert "LH_BIN=1" in url
    assert "_sop=10" in url
    assert "_udhi=450.00" in url
    assert "LH_ItemCondition=1000" in url
    print("✅ test_ebay_url_builder PASSED")


def test_junk_filters():
    # 1. Box only
    valid, reason = is_valid_genuine_listing("AMD Ryzen 9 9950X Box Only No CPU")
    assert not valid
    assert "señuelo" in reason.lower()

    # 2. For parts
    valid, reason = is_valid_genuine_listing("AMD Ryzen 9 9950X for parts bent pins")
    assert not valid

    # 3. Genuine listing
    valid, reason = is_valid_genuine_listing("AMD Ryzen 9 9950X 16-Core Desktop CPU AM5 4.3GHz")
    assert valid
    print("✅ test_junk_filters PASSED")


if __name__ == "__main__":
    test_ebay_url_builder()
    test_junk_filters()
