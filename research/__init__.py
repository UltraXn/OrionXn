"""Investigación de verdad para orion (reemplaza al deep_research que solo pegaba búsquedas).

Flujo: el LLM divide la pregunta en subconsultas -> búsqueda en paralelo -> se eligen
las fuentes que más se repiten -> se leen enteras (con la lectura protegida de tools.py,
que usa Sirius CDP) -> se limpian con posting_guard -> el LLM sintetiza con citas [n]
-> el informe se guarda en el Vault (solo el Creador).

- web.py: búsqueda estructurada (Tavily o DuckDuckGo) y lectura de páginas.
- engine.py: el flujo, con búsqueda/lectura/LLM inyectables para tests.
- tool.py: herramienta deep_research (modo rápido en línea, profundo en segundo plano con aviso por DM).
"""
