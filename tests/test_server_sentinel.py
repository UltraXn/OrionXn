import os

import pytest

from deals.server_sentinel import ServerRecord, calculate_mvi, get_best_minecraft_deals, init_db, upsert_server

TEST_DB = "test_servers.db"


@pytest.fixture
def clean_db():
    if os.path.exists(TEST_DB):
        os.remove(TEST_DB)
    conn = init_db(TEST_DB, auto_seed=False)
    conn.close()
    yield TEST_DB
    if os.path.exists(TEST_DB):
        os.remove(TEST_DB)


def test_calculate_mvi_minecraft():
    # Ryzen 7 / Core i7 in Miami with NVMe should have high MVI score
    mvi_miami = calculate_mvi(single_thread_score=2850, price_usd=45.0, storage_type="NVMe", datacenter="Miami, FL")
    assert mvi_miami > 90.0

    # Old Xeon with HDD in Europe should have terrible MVI score
    mvi_xeon_hdd = calculate_mvi(
        single_thread_score=1400, price_usd=45.0, storage_type="HDD", datacenter="Falkenstein, Germany"
    )
    assert mvi_xeon_hdd < 30.0


def test_upsert_server_and_history(clean_db):
    server = ServerRecord(
        server_id="hetzner_ax41_us",
        provider="Hetzner US",
        name="AX41-NVMe",
        cpu_model="AMD Ryzen 5 3600",
        cpu_cores=6,
        single_thread_score=2600,
        multi_thread_score=17800,
        ram_gb=64,
        storage_type="NVMe",
        storage_desc="2x 512GB NVMe",
        datacenter="Ashburn, VA",
        country="US",
        price_usd=45.0,
        setup_fee_usd=0.0,
        url="https://www.hetzner.com/dedicated-rootserver/matrix-ax/",
        is_in_stock=1,
    )

    change = upsert_server(clean_db, server)
    assert change == "NEW_LISTING"

    # Test price drop
    server.price_usd = 39.0
    change_drop = upsert_server(clean_db, server)
    assert change_drop == "PRICE_DROP"

    deals = get_best_minecraft_deals(clean_db, max_price=50.0, target_region="NA")
    assert len(deals) == 1
    assert deals[0]["name"] == "AX41-NVMe"
    assert deals[0]["price_usd"] == 39.0


def test_extract_server_from_text_valid():
    from deals.server_sentinel import extract_server_from_text

    title = "[ReliableSite] Ryzen 5 3600 - 64GB DDR4 - 1TB NVMe - Miami, FL - $45/mo"
    text = "Flash Sale! AMD Ryzen 5 3600 6-core processor, 64GB DDR4 RAM, 1TB NVMe SSD storage in our Miami Datacenter. Order now for $45/month with free setup!"
    url = "https://www.webhostingtalk.com/showthread.php?t=999999"

    record = extract_server_from_text(title, text, url, require_na=True)
    assert record is not None
    assert "Ryzen 5 3600" in record.cpu_model
    assert record.ram_gb == 64
    assert record.storage_type == "NVMe"
    assert "Miami" in record.datacenter
    assert record.price_usd == 45.0
    assert record.single_thread_score >= 2500
    assert record.mvi_score > 80.0


def test_extract_server_from_text_rejects_xeon_and_expensive():
    from deals.server_sentinel import extract_server_from_text

    # 1. Old Xeon should be rejected (low IPC for Minecraft)
    title_xeon = "[BudgetNode] Dual Xeon E5-2670v2 64GB RAM 2x2TB HDD $35/mo"
    text_xeon = "Cheap server in Miami. Dual Intel Xeon E5-2670v2, 64GB RAM, 2TB HDD, $35/mo."
    assert extract_server_from_text(title_xeon, text_xeon, "https://example.com/1", require_na=True) is None

    # 2. Over budget should be rejected
    title_exp = "[FastHost] Ryzen 9 7950X - 128GB DDR5 - Miami - $160/mo"
    text_exp = "Beast server, AMD Ryzen 9 7950X, 128GB RAM, 2TB NVMe, Miami, $160/month."
    assert extract_server_from_text(title_exp, text_exp, "https://example.com/2", require_na=True) is None

    # 3. Non-NA location should be rejected when require_na=True
    title_eu = "[Hetzner] AMD Ryzen 5 3600 - 64GB RAM - Falkenstein Germany - $40/mo"
    text_eu = "Ryzen 5 3600 in Germany datacenter, NVMe SSD, $40/month."
    assert extract_server_from_text(title_eu, text_eu, "https://example.com/3", require_na=True) is None


def test_parse_wht_rss_ingestion(clean_db):
    from deals.server_sentinel import parse_wht_rss

    sample_rss = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>WebHostingTalk Dedicated Hosting Offers</title>
        <item>
          <title>[ReliableSite] AMD Ryzen 5 3600 - 64GB RAM - 1TB NVMe - Miami FL - $45/mo</title>
          <link>https://www.webhostingtalk.com/showthread.php?t=1999991</link>
          <description>High performance Minecraft bare metal! AMD Ryzen 5 3600, 64GB DDR4, 1TB NVMe in Miami, Florida datacenter. $45/month no setup fee.</description>
        </item>
        <item>
          <title>[OldHost] Dual Xeon E5-2680v4 - 128GB RAM - $40/mo</title>
          <link>https://www.webhostingtalk.com/showthread.php?t=1999992</link>
          <description>Cheap dual Intel Xeon E5-2680v4 with 128GB RAM and SATA HDDs in Chicago for $40/mo.</description>
        </item>
      </channel>
    </rss>
    """

    events = parse_wht_rss(clean_db, xml_content=sample_rss, verify_urls=False, require_na=True)
    assert len(events) == 1
    assert events[0]["change_type"] == "NEW_LISTING"
    assert events[0]["server"].price_usd == 45.0
    assert "Ryzen 5 3600" in events[0]["server"].cpu_model


def test_parse_hetzner_market(clean_db):
    from deals.server_sentinel import parse_hetzner_market

    sample_json = [
        {
            "id": 101,
            "cpu": "AMD Ryzen 5 3600",
            "ram_gb": 64,
            "storage_desc": "2x 512GB NVMe",
            "datacenter": "Ashburn, VA",
            "country": "US",
            "price": 43.50,
            "url": "https://www.hetzner.com/dedicated-rootserver/matrix-ax/",
        },
        {
            "id": 102,
            "cpu": "Intel Core i7-8700",
            "ram_gb": 64,
            "storage_desc": "2x 512GB NVMe",
            "datacenter": "Falkenstein",
            "country": "DE",
            "price": 38.00,
            "url": "https://www.hetzner.com/dedicated-rootserver/sb/",
        },
    ]

    # Filter only US
    events = parse_hetzner_market(clean_db, json_data=sample_json, target_country="US", max_price=50.0)
    assert len(events) == 1
    assert events[0]["server"].datacenter == "Ashburn"
    assert events[0]["server"].country == "US"
    assert events[0]["server"].price_usd == 43.50
