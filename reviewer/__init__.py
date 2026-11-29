"""
reviewer — Orion Autonomous Reviewer Engine
===========================================
Doble cabeza de evaluación para Pushes y Pull Requests:
- 🗡️ Orion Blade [Architect]: Cirujano de código, minimalismo, fidelidad visual y eliminación de boilerplate.
- 🛡️ Orion Aegis [SecOps]: Centinela de seguridad, escaneo de secretos, análisis AST, OWASP y SecTDD.
"""

from .blade_architect import evaluate_blade_architect
from .aegis_secops import evaluate_aegis_secops
from .engine import run_unified_audit

__all__ = [
    "evaluate_blade_architect",
    "evaluate_aegis_secops",
    "run_unified_audit",
]
