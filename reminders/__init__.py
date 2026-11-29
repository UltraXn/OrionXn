"""Recordatorios, tareas y SLA de proyectos para orion.

- timeparse.py: "mañana a las 10", "en 2 horas", "el viernes 18:00" -> fecha.
- store.py: recordatorios y avisos de SLA ya enviados (DATA_DIR/reminders.db).
- sla.py: lee los SLA escritos en las notas del Vault ("SLA 24h (Límite: 2026-09-03)").
- tool.py: herramientas reminder y sla_status.

El aviso periódico por DM vive en cogs/reminders.py.
"""
