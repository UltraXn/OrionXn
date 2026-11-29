from initiative.info_diet import InfoDietCurator


def test_info_diet_filters_slop_and_ranks():
    curator = InfoDietCurator()
    items = [
        {"title": "10 ways AI will change the world (Sponsored)", "snippet": "Click here to buy our course"},
        {
            "title": "Release v2.0 of fastembed with ONNX Runtime 1.20",
            "snippet": "Technical changelog: 40% memory reduction",
        },
    ]
    curated = curator.filter_and_rank(items)
    assert len(curated) == 1
    assert "fastembed" in curated[0]["title"].lower()


def test_info_diet_extracts_cve_priority():
    curator = InfoDietCurator()
    items = [
        {"title": "Opinion: why I hate microservices", "snippet": "My personal blog post about architecture"},
        {
            "title": "CVE-2026-1234: Remote code execution in glibc",
            "snippet": "Critical severity buffer overflow in gethostbyname",
        },
    ]
    curated = curator.filter_and_rank(items)
    assert len(curated) == 2
    assert "cve-2026-1234" in curated[0]["title"].lower()
    assert curated[0].get("score", 0) > curated[1].get("score", 0)


def test_curated_info_diet_section_for_daily_briefing():
    from orion_bot import _build_curated_info_diet_section

    items = [
        {"title": "10 ways to buy our course (Sponsored)", "snippet": "affiliate click here"},
        {"title": "SQLite 3.50 performance notes", "snippet": "Minor latency improvement"},
        {"title": "CVE-2026-9999 Remote Code Execution", "snippet": "Critical security advisory"},
    ]
    section = _build_curated_info_diet_section(items=items, limit=2)
    assert "InfoDiet" in section
    assert "Sponsored" not in section
    assert section.index("CVE-2026-9999") < section.index("SQLite 3.50")
