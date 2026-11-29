"""Constelación de orion: catálogo único de sus nodos y servicios (nombre estelar,
id técnico, rol, entorno) y registro de cuándo se vio por última vez a cada uno.

- catalog.py: quién es quién (Rigel = AGY-IDE, Sirius Dogo, Sirius Canis...).
- presence.py: última señal de cada nodo (WebSocket, poll, respuestas, sync).
- tool.py: herramienta node_status y bloque de contexto para el prompt.

Los ids técnicos (AGY-IDE, AGY-Termux, AGY-Kali, OCI) no cambian: los nombres
estelares son alias para hablar con Nero.
"""
