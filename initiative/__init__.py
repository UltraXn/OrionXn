"""Motor de iniciativa: orion habla primero.

- signals.py: junta lo que vale la pena contar o preguntar (recordatorios, SLA, nodos sin
  señal, ofertas marcadas 'interesa', errores de la telemetría, temas que sigue).
- briefing.py: arma el briefing de la mañana y el cierre de la noche.
- store.py: qué ya dijo y cuándo (para no repetirse) y los temas que sigue (DATA_DIR/initiative.db).
- engine.py: el ciclo: horario de sueño, briefing, cierre, una pregunta a la vez, curiosidad.
- tool.py: herramientas briefing y follow_topic.

Modo elegido por Nero (23 oct 2026): libre, sin tope diario; solo respeta el horario de sueño
y deja un espacio mínimo entre mensajes. Nada irreversible: solo habla, pregunta e investiga.
"""
