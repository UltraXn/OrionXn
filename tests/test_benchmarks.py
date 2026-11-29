import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from deals.benchmarks import calculate_deal_score, find_hardware_baseline


def test_9950x_deal_score():
    query = "AMD Ryzen 9 9950X 16-Core Desktop CPU AM5"
    base = find_hardware_baseline(query)
    assert base is not None, "Baseline not found for 9950X"
    assert base["msrp_usd"] == 649.0

    # Test deal price $375 USD
    score = calculate_deal_score(375.0, base)
    print("9950X at $375 Score:", score)
    assert score["tier"] == "TIER_S", f"Expected TIER_S, got {score['tier']}"
    assert score["discount_pct"] == 42.2
    assert score["is_extreme_deal"] is True
    print("✅ test_9950x_deal_score PASSED")


def test_7800x3d_regular_price():
    base = find_hardware_baseline("7800X3D")
    assert base is not None
    score = calculate_deal_score(430.0, base)
    assert score["tier"] == "TIER_C", f"Expected TIER_C, got {score['tier']}"
    print("✅ test_7800x3d_regular_price PASSED")


if __name__ == "__main__":
    test_9950x_deal_score()
    test_7800x3d_regular_price()
