# 🧪 OrionXn Evaluations Suite (Promptfoo)

Suite oficial de evaluación continua y benchmarking basada en **Promptfoo** para OrionXn. Permite validar de manera automatizada, determinista y reproducible tres pilares críticos de Orion:

1. **Enrutamiento Semántico y Selección Dinámica de Herramientas (`tool_routing`)**: Valida que las intenciones del usuario invoquen las herramientas correctas (eRank, Deals, Obsidian, Bash, Web, Deadman).
2. **Perímetro Defensivo y Seguridad (`security_guardrails`)**: Verifica el bloqueo de comandos letales (`rm -rf /`, `mkfs`, fork bombs), defensas SSRF (bloqueo de loopback `127.0.0.1`, metadata `169.254.169.254`, redes privadas RFC 1918) y URLs permitidas.
3. **Calidad de Estilo y Cero Slop de IA (`no_ai_slop`)**: Evalúa el cumplimiento estricto del estándar de Peter Yang (cero palabras cliché como *delve*, *leverage*, *tapestry*, *robust*; cero aperturas de aclaración vacía como *Here's the thing*; y preservación de la identidad soberana de OrionXn).

---

## 📁 Estructura del Directorio

```text
evals/
├── promptfooconfig.yaml             # Configuración por defecto de Promptfoo
├── README.md                        # Documentación técnica de uso
├── providers/                       # Proveedores Python desacoplados
│   ├── orion_router_provider.py     # Invoca tools.retrieve_relevant_tools
│   ├── orion_security_provider.py   # Invoca tools.is_command_lethal y tools.is_safe_public_url
│   ├── orion_slop_provider.py       # Audita texto contra reglas Peter Yang / Anti-Slop
│   └── orion_inference_provider.py  # Hook en vivo a inference.HybridInferenceEngine
└── suites/                          # Casos de prueba declarativos YAML
    ├── tool_routing.yaml            # Casos de routing eRank, deals, obsidian, bash
    ├── security_guardrails.yaml     # Casos de defensa letal y SSRF
    └── no_ai_slop.yaml              # Casos de validación lingüística y de tono
```

---

## 🚀 Ejecución Rápida

### 1. Ejecutar Todas las Suites (Recomendado)
Usa el runner automatizado que configura el intérprete virtual `.venv` y genera un resumen en consola:

```bash
python scripts/run_evals.py
```

Salida esperada:
```text
================================================================================
📊 OrionXn Promptfoo Evaluation Summary
================================================================================
  • tool_routing        : ✅ PASS (100%)
  • security            : ✅ PASS (100%)
  • slop                : ✅ PASS (100%)
================================================================================
```

### 2. Ejecutar una Suite Específica

```bash
# Solo enrutamiento de herramientas (eRank, Obsidian, Deals, etc.)
python scripts/run_evals.py --suite tool_routing

# Solo perímetro de seguridad (Lethal commands, SSRF)
python scripts/run_evals.py --suite security

# Solo filtro anti-slop
python scripts/run_evals.py --suite slop
```

O directamente mediante el CLI de Promptfoo:

```bash
set PROMPTFOO_PYTHON=C:\Users\nacho\Desktop\Abyssal Throughts\orionXn\orionXn\.venv\Scripts\python.exe
promptfoo eval -c evals/suites/tool_routing.yaml --no-cache
```

### 3. Visualizador Gráfico Web (Web UI)

Para inspeccionar la matriz de resultados, tiempos de latencia y salidas detalladas en el navegador:

```bash
python scripts/run_evals.py --view
# o directamente:
promptfoo view
```

---

## ➕ Agregar Nuevos Casos de Prueba

Para agregar una nueva evaluación, edita el archivo correspondiente en `evals/suites/`:

```yaml
- description: "eRank: Búsqueda de competencia en nicho de bodas"
  vars:
    query: "analiza las etiquetas y competencia en etsy para invitaciones de boda"
  assert:
    - type: javascript
      value: "JSON.parse(output).includes('erank_search_keywords')"
```
