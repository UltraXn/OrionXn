from initiative.vault_janitor import VaultJanitor


def test_vault_janitor_suggests_existing_wikilinks():
    janitor = VaultJanitor()
    suggestions = janitor.find_link_opportunities(
        content="Estuve probando FastEmbed y la latencia fue de 3ms.",
        known_titles=["FastEmbed", "OmniRoute", "LiveKit"],
    )
    assert "FastEmbed" in suggestions


def test_vault_janitor_ignores_code_blocks_and_yaml():
    janitor = VaultJanitor()
    content = """---
title: FastEmbed
tags: [ai, fastembed]
---
# Introducción
```python
# FastEmbed no debe sugerirse aquí
import fastembed
```
Pero en este párrafo libre sí mencionamos FastEmbed y OmniRoute."""
    suggestions = janitor.find_link_opportunities(content=content, known_titles=["FastEmbed", "OmniRoute"])
    assert "FastEmbed" in suggestions
    assert "OmniRoute" in suggestions


def test_vault_janitor_ignores_already_linked():
    janitor = VaultJanitor()
    content = "Ya está enlazado [[FastEmbed]] pero OmniRoute no."
    suggestions = janitor.find_link_opportunities(content=content, known_titles=["FastEmbed", "OmniRoute"])
    assert "FastEmbed" not in suggestions
    assert "OmniRoute" in suggestions
