import asyncio

from reviewer.aegis_secops import (
    parse_manifest_dependencies,
    patch_manifest_content,
    resolve_safe_version,
    scan_manifests_for_cves,
)


def test_parse_manifest_dependencies():
    manifests = {
        "frontend/package.json": """{
            "dependencies": {
                "react": "^19.0.0",
                "lodash": "~4.17.15",
                "motion": "12.4.7"
            },
            "devDependencies": {
                "typescript": "^5.7.0"
            }
        }""",
        "requirements.txt": """
aiohttp==3.8.0
pydantic>=2.0.0
# Comentario
flask~=2.2.0
""",
    }

    items = parse_manifest_dependencies(manifests)
    pkgs = {it["package"]: it for it in items}

    assert "react" in pkgs
    assert pkgs["react"]["clean_version"] == "19.0.0"
    assert pkgs["react"]["prefix"] == "^"
    assert pkgs["react"]["ecosystem"] == "npm"

    assert "lodash" in pkgs
    assert pkgs["lodash"]["clean_version"] == "4.17.15"
    assert pkgs["lodash"]["prefix"] == "~"

    assert "aiohttp" in pkgs
    assert pkgs["aiohttp"]["clean_version"] == "3.8.0"
    assert pkgs["aiohttp"]["ecosystem"] == "PyPI"


def test_resolve_safe_version():
    current = "4.17.15"
    candidate_fixes = ["4.17.19", "4.17.20", "4.17.21"]
    safe = resolve_safe_version(current, candidate_fixes)
    assert safe == "4.17.21"

    # Si no hay fixes mayores, retorna None
    assert resolve_safe_version("5.0.0", ["4.17.21"]) is None


def test_patch_manifest_content():
    orig_json = """{
  "dependencies": {
    "lodash": "^4.17.15",
    "react": "^19.0.0"
  }
}"""
    patched = patch_manifest_content(orig_json, "lodash", "4.17.15", "4.17.21", "^", "package.json")
    assert '"lodash": "^4.17.21"' in patched
    assert '"react": "^19.0.0"' in patched


def test_scan_manifests_for_cves_real_osv():
    async def _run():
        # Test real contra OSV.dev con una dependencia vulnerable histórica
        manifests = {
            "package.json": """{
  "dependencies": {
    "lodash": "^4.17.15"
  }
}"""
        }

        cve_findings, cve_patches = await scan_manifests_for_cves(manifests)
        assert len(cve_findings) > 0

        lodash_finding = next((f for f in cve_findings if f["package"] == "lodash"), None)
        assert lodash_finding is not None
        assert lodash_finding["current_version"] == "4.17.15"
        assert lodash_finding["fixed_version"] is not None

        # Verificar que generó el parche en el manifiesto con la versión segura
        assert "package.json" in cve_patches
        assert f'"lodash": "^{lodash_finding["fixed_version"]}"' in cve_patches["package.json"]

    asyncio.run(_run())


if __name__ == "__main__":
    test_parse_manifest_dependencies()
    test_resolve_safe_version()
    test_patch_manifest_content()
    asyncio.run(test_scan_manifests_for_cves_real_osv())
    print("ALL AEGIS SCA TESTS PASSED!")
