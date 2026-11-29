"""
Preset de Investigación de 6 Horas: Tienda de Invitaciones Web en Canva para Etsy
(Fases 1 y 2 - S04 a S10).

Define los 7 pasos estructurados de investigación profunda con directivas de sistema,
queries específicas y generadores de artefactos CSV financieros y SEO multicanal.
"""

from __future__ import annotations

import csv
import io
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from research.cloud_toolkit import atomic_write_vault

try:
    from research.orion_breeding_engine import compute_fitness_score, generate_initial_camada_15
except ImportError:
    compute_fitness_score = None  # type: ignore
    generate_initial_camada_15 = None  # type: ignore

logger = logging.getLogger("orionXn.research.etsy_preset")

ETSY_PRESET_NAME = "etsy_invitaciones"

__all__ = [
    "ETSY_PRESET_NAME",
    "WorkerStepSpec",
    "build_etsy_csv_artifacts",
    "deploy_etsy_preset_artifacts",
    "get_etsy_preset_steps",
]


@dataclass
class WorkerStepSpec:
    step_order: int
    code: str  # "S04" through "S10"
    title: str
    target_file: str
    queries: List[str]
    system_instructions: str
    min_words: int = 400
    csv_artifact: Optional[Tuple[str, str]] = None


def _calculate_platform_fee_row(platform: str, p: float) -> List[str]:
    """Calcula la fila de desglose de comisiones para una plataforma y precio dados."""
    if platform == "Etsy":
        costo_var_etsy = round(p * 0.065, 2)
        pasarela_etsy = round(p * 0.03 + 0.25, 2)
        total_comision_etsy = round(0.20 + costo_var_etsy + pasarela_etsy, 2)
        neto_etsy = round(p - total_comision_etsy, 2)
        margen_etsy = round((neto_etsy / p) * 100.0, 2)
        return [
            "Etsy",
            f"{p:.2f}",
            "0.20",
            "6.50",
            f"{costo_var_etsy:.2f}",
            f"{pasarela_etsy:.2f}",
            f"{total_comision_etsy:.2f}",
            f"{neto_etsy:.2f}",
            f"{margen_etsy:.2f}",
            "Marketplace Facilitator: Etsy recauda y liquida Sales Tax y EU VAT automáticamente",
        ]
    if platform == "Creative Market":
        total_comision_cm = round(p * 0.50, 2)
        neto_cm = round(p - total_comision_cm, 2)
        margen_cm = round((neto_cm / p) * 100.0, 2)
        return [
            "Creative Market",
            f"{p:.2f}",
            "0.00",
            "50.00",
            f"{total_comision_cm:.2f}",
            "0.00",
            f"{total_comision_cm:.2f}",
            f"{neto_cm:.2f}",
            f"{margen_cm:.2f}",
            "Catálogo curado de alta gama, admite tickets altos ($35-$45 USD), remite impuestos mundiales",
        ]
    if platform == "Stan Store":
        pasarela_stan = round(p * 0.029 + 0.30, 2)
        neto_stan = round(p - pasarela_stan, 2)
        margen_stan = round((neto_stan / p) * 100.0, 2)
        return [
            "Stan Store",
            f"{p:.2f}",
            "0.00",
            "0.00",
            "0.00",
            f"{pasarela_stan:.2f}",
            f"{pasarela_stan:.2f}",
            f"{neto_stan:.2f}",
            f"{margen_stan:.2f}",
            "Checkout móvil 1-toque Apple Pay / Google Pay, requiere suscripción $29/mes amortizada",
        ]
    if platform == "Shopify":
        pasarela_shopify = round(p * 0.029 + 0.30, 2)
        neto_shopify = round(p - pasarela_shopify, 2)
        margen_shopify = round((neto_shopify / p) * 100.0, 2)
        return [
            "Shopify",
            f"{p:.2f}",
            "0.00",
            "0.00",
            "0.00",
            f"{pasarela_shopify:.2f}",
            f"{pasarela_shopify:.2f}",
            f"{neto_shopify:.2f}",
            f"{margen_shopify:.2f}",
            "Entrega digital cifrada vía Filemonk/SendOwl, soporte nativo Meta Pixel CAPI",
        ]
    if platform == "Lemon Squeezy":
        costo_var_ls = round(p * 0.05, 2)
        total_comision_ls = round(costo_var_ls + 0.50, 2)
        neto_ls = round(p - total_comision_ls, 2)
        margen_ls = round((neto_ls / p) * 100.0, 2)
        return [
            "Lemon Squeezy",
            f"{p:.2f}",
            "0.50",
            "5.00",
            f"{costo_var_ls:.2f}",
            "0.00",
            f"{total_comision_ls:.2f}",
            f"{neto_ls:.2f}",
            f"{margen_ls:.2f}",
            "Merchant of Record (MoR): asume 100% de la responsabilidad fiscal de Sales Tax y VAT internacional",
        ]
    return []


def _build_calculadora_comisiones_csv() -> str:
    """
    Genera el desglose financiero comparativo de comisiones, tarifas fijas y margen neto
    para 4 puntos de precio ($15, $18, $24, $28 USD) a través de 5 plataformas:
    Etsy, Creative Market, Stan Store, Shopify y Lemon Squeezy.
    """
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")

    # Encabezados formales del modelo financiero
    writer.writerow(
        [
            "plataforma",
            "precio_usd",
            "tarifa_fija_usd",
            "comision_pct",
            "costo_variable_usd",
            "costo_pasarela_usd",
            "comision_total_usd",
            "ingreso_neto_usd",
            "margen_neto_pct",
            "notas_modelo_fiscal",
        ]
    )

    platforms = ("Etsy", "Creative Market", "Stan Store", "Shopify", "Lemon Squeezy")
    for p in (15.0, 18.0, 24.0, 28.0):
        for plat in platforms:
            writer.writerow(_calculate_platform_fee_row(plat, p))

    return output.getvalue()


def _build_seo_keywords_csv() -> str:
    """
    Genera el banco de 50 palabras clave de cola larga para el mercado de EE.UU. y UK,
    junto con 5 combinaciones de 13 tags obligatorios optimizados para el algoritmo de Etsy.
    """
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")

    writer.writerow(
        [
            "tipo",
            "categoria",
            "keyword",
            "mercado",
            "intencion",
            "volumen_relativo",
            "competencia_etsy",
        ]
    )

    # 50 Keywords de cola larga
    keywords_data = [
        ("canva wedding website template", "Principal", "US/UK", "Transaccional", "Alto", "Media"),
        ("digital wedding invitation with rsvp", "Funcional", "US/UK", "Transaccional", "Alto", "Alta"),
        ("mobile wedding invitation website", "Mobile", "US", "Transaccional", "Alto", "Baja"),
        ("canva mobile wedding site", "Mobile", "US", "Transaccional", "Medio", "Baja"),
        ("interactive wedding invitation link", "Interactividad", "US/UK", "Informativo/Compra", "Medio", "Baja"),
        ("electronic wedding website template", "Digital", "US/UK", "Transaccional", "Medio", "Media"),
        ("paperless wedding invite website", "Sostenible", "US", "Transaccional", "Medio", "Baja"),
        ("canva wedding site with hotel blocks", "Logística", "US", "Transaccional", "Medio", "Muy Baja"),
        ("online wedding invitation with meal choice", "Banquete", "US", "Transaccional", "Medio", "Muy Baja"),
        ("smartphone wedding invitation website", "Mobile", "US/UK", "Transaccional", "Medio", "Baja"),
        ("minimalist wedding website canva", "Estilo Minimal", "US/UK", "Transaccional", "Alto", "Media"),
        ("modern luxury wedding website template", "Estilo Lujo", "US/UK", "Transaccional", "Alto", "Media"),
        ("black tie wedding website canva", "Estilo Etiqueta", "US", "Transaccional", "Medio", "Baja"),
        ("boho terracotta wedding website template", "Estilo Boho", "US", "Transaccional", "Medio", "Media"),
        ("sage green wedding website canva", "Color Garden", "US/UK", "Transaccional", "Medio", "Media"),
        ("dusty blue wedding website template", "Color Coastal", "US/UK", "Transaccional", "Medio", "Media"),
        ("champagne gold editorial wedding site", "Estilo Editorial", "US", "Transaccional", "Medio", "Baja"),
        ("gothic romantic dark wedding website", "Estilo Moody", "US", "Transaccional", "Bajo", "Muy Baja"),
        ("garden party floral wedding website", "Estilo Jardín", "US/UK", "Transaccional", "Medio", "Media"),
        ("destination wedding website with travel guide", "Destino", "US/UK", "Transaccional", "Medio", "Baja"),
        ("elopement announcement website template", "Destino", "US", "Transaccional", "Medio", "Baja"),
        ("canva save the date website template", "Complemento", "US/UK", "Transaccional", "Alto", "Media"),
        ("digital wedding itinerary website", "Logística", "US", "Transaccional", "Medio", "Baja"),
        ("interactive envelope reveal wedding website", "Interactividad", "US", "Transaccional", "Medio", "Muy Baja"),
        ("canva wedding landing page template", "Técnico", "US/UK", "Transaccional", "Medio", "Baja"),
        ("wedding website with honeyfund registry", "Regalos", "US", "Transaccional", "Medio", "Muy Baja"),
        ("budget friendly wedding website template", "Económico", "US/UK", "Transaccional", "Alto", "Media"),
        ("instant download canva wedding site", "Descarga", "US/UK", "Transaccional", "Alto", "Media"),
        ("elegant script wedding website canva", "Tipografía", "US/UK", "Transaccional", "Medio", "Media"),
        ("bilingual wedding website template us eu", "Internacional", "US/UK", "Transaccional", "Bajo", "Muy Baja"),
        ("canva wedding website template uk", "Regional UK", "UK", "Transaccional", "Medio", "Baja"),
        ("luxury destination wedding website", "Destino", "US/UK", "Transaccional", "Medio", "Baja"),
        ("canva wedding invitation with registry", "Regalos", "US", "Transaccional", "Alto", "Media"),
        ("editorial wedding website mobile responsive", "Mobile", "US", "Transaccional", "Medio", "Baja"),
        ("chic micro wedding website template", "Micro-boda", "US/UK", "Transaccional", "Medio", "Baja"),
        ("sustainable digital wedding invitation website", "Sostenible", "US/UK", "Transaccional", "Bajo", "Muy Baja"),
        ("canva wedding website template adults only", "Etiqueta", "US", "Transaccional", "Medio", "Muy Baja"),
        ("wedding website with schedule of events", "Itinerario", "US", "Transaccional", "Medio", "Baja"),
        ("italian summer wedding website canva", "Destino", "US/UK", "Transaccional", "Medio", "Muy Baja"),
        ("coastal wedding website canva template", "Destino", "US", "Transaccional", "Medio", "Baja"),
        ("art deco vintage wedding website template", "Estilo Vintage", "US/UK", "Transaccional", "Bajo", "Muy Baja"),
        ("formal evening wedding website canva", "Estilo Etiqueta", "US", "Transaccional", "Medio", "Baja"),
        ("canva wedding suite website and save date", "Bundle", "US/UK", "Transaccional", "Medio", "Baja"),
        ("interactive rsvp wedding website google forms", "Técnico", "US", "Transaccional", "Medio", "Muy Baja"),
        ("clean simple wedding website canva", "Estilo Minimal", "US/UK", "Transaccional", "Alto", "Media"),
        ("autumn fall wedding website template", "Estacional Q4", "US", "Transaccional", "Medio", "Baja"),
        ("spring blossom wedding website canva", "Estacional Q2", "US/UK", "Transaccional", "Medio", "Baja"),
        ("winter holiday wedding website template", "Estacional Q1", "US/UK", "Transaccional", "Medio", "Baja"),
        ("canva link in bio wedding website", "Social", "US", "Transaccional", "Medio", "Baja"),
        ("all in one digital wedding invitation website", "Bundle", "US/UK", "Transaccional", "Medio", "Baja"),
    ]

    for kw, cat, mkt, intent, vol, comp in keywords_data:
        writer.writerow(["keyword", cat, kw, mkt, intent, vol, comp])

    # 5 Combinaciones de 13 tags únicos para Etsy (cada tag <= 20 caracteres estrictos)
    tag_sets = [
        (
            "Set 1 - Minimalist Modern",
            [
                "wedding website",
                "canva template",
                "digital invitation",
                "mobile wedding site",
                "rsvp website canva",
                "wedding site mobile",
                "electronic invite",
                "modern wedding site",
                "canva wedding web",
                "minimalist website",
                "paperless wedding",
                "online rsvp invite",
                "editable canva site",
            ],
        ),
        (
            "Set 2 - Luxury Black Tie",
            [
                "black tie wedding",
                "luxury wedding site",
                "editorial wedding",
                "canva wedding invite",
                "formal wedding site",
                "wedding website rsvp",
                "champagne gold site",
                "monogram invite web",
                "phone wedding invite",
                "classy wedding web",
                "wedding mobile site",
                "high end wedding web",
                "wedding suite web",
            ],
        ),
        (
            "Set 3 - Boho Terracotta",
            [
                "boho wedding website",
                "terracotta wedding",
                "rustic wedding site",
                "canva wedding link",
                "desert wedding site",
                "boho digital invite",
                "earthy wedding site",
                "warm terracotta web",
                "bohemian invite web",
                "destination wedding",
                "online wedding site",
                "pampa grass wedding",
                "canva rsvp template",
            ],
        ),
        (
            "Set 4 - Garden Romantic",
            [
                "garden wedding site",
                "sage green wedding",
                "dusty blue wedding",
                "floral wedding site",
                "spring wedding site",
                "botanical wedding",
                "romantic wedding web",
                "olive branch invite",
                "outdoor wedding site",
                "canva floral invite",
                "summer wedding site",
                "pastel wedding site",
                "canva website rsvp",
            ],
        ),
        (
            "Set 5 - Mobile Interactive Suite",
            [
                "mobile wedding web",
                "interactive invite",
                "wedding website link",
                "envelope reveal web",
                "digital rsvp form",
                "canva bride site",
                "instant wedding site",
                "smartphone wedding",
                "hotel block wedding",
                "wedding itinerary",
                "paperless invite",
                "canva suite website",
                "custom wedding link",
            ],
        ),
    ]

    for cat_name, tags in tag_sets:
        # Serializar tags separados por coma
        serialized_tags = ", ".join(tags)
        writer.writerow(
            ["tag_set", cat_name, serialized_tags, "US/UK", "Etsy Tags SEO", "Etsy Native (13)", "Estricto <= 20 chars"]
        )

    return output.getvalue()


def build_etsy_csv_artifacts() -> Dict[str, str]:
    """
    Construye y retorna el diccionario con los dos artefactos CSV del preset:
    - Calculadora financiera multicanal ($15, $18, $24, $28 en 5 plataformas).
    - Banco de 50 palabras clave US/UK + 5 sets de 13 tags únicos para Etsy.
    """
    return {
        (
            "10-Proyectos/Etsy_Invitaciones/final/calculadora_comisiones_multicanal.csv"
        ): _build_calculadora_comisiones_csv(),
        "10-Proyectos/Etsy_Invitaciones/final/seo_50_keywords_us_uk.csv": _build_seo_keywords_csv(),
    }


def deploy_etsy_preset_artifacts(vault_dir: Optional[Path] = None) -> List[Path]:
    """
    Escribe de forma atómica los artefactos CSV en el Vault usando atomic_write_vault.
    Retorna la lista de rutas generadas.
    """
    csvs = build_etsy_csv_artifacts()
    written_paths: List[Path] = []
    for relative_path, content in csvs.items():
        dest = atomic_write_vault(relative_path, content, vault_dir=vault_dir)
        written_paths.append(dest)
        logger.info("Artefacto CSV escrito de forma atómica: %s", dest)
    return written_paths


def get_etsy_preset_steps() -> List[WorkerStepSpec]:
    """
    Retorna la lista ordenada de los 7 pasos estructurados (S04 a S10)
    que componen la investigación profunda de 6 horas para Etsy Invitaciones.
    """
    csv_dict = build_etsy_csv_artifacts()
    calc_csv = csv_dict["10-Proyectos/Etsy_Invitaciones/final/calculadora_comisiones_multicanal.csv"]
    seo_csv = csv_dict["10-Proyectos/Etsy_Invitaciones/final/seo_50_keywords_us_uk.csv"]

    s04_instructions = (
        "Eres un Staff Fullstack Engineer y Director de Operaciones Digitales de Orion. "
        "Tu objetivo es formalizar el entregable final S04: Pipeline Operativo, Flujo de Creación y Tiempos en Canva "
        "para el proyecto conjunto de Ultra y Mochi (Etsy Invitaciones Web).\n\n"
        "REQUISITOS OBLIGATORIOS Y CRITERIOS DE ACEPTACIÓN:\n"
        "1. Flujo de ensamblado en Canva: Detallar paso a paso la creación de una Familia "
        "Semilla Padre (Hero, Sobre interactivo, "
        "Itinerario, Bloques de Hotel, Registro de Regalos, RSVP Online con selección de "
        "menú). Establecer un tiempo estandarizado "
        "de diseño de máximo 4 horas por Semilla.\n"
        "2. Flujo de derivación de Mutantes: Procedimiento reproducible para generar los "
        "2 mutantes por semilla en menos de "
        "45 minutos por variante (recombinación de paleta WCAG AA, triada tipográfica "
        "Canva Free y elementos decorativos).\n"
        "3. Digital Delivery Kit: Especificación técnica y visual de la plantilla PDF de "
        "entrega interactiva de 1 página con captura de pantalla, "
        "enlace bloqueado de plantilla de Canva (*.canva.com/template) y video-tutorial "
        "de 2 minutos para evitar que el comprador rompa el layout.\n"
        "4. Carga horaria semanal: Verificar que el compromiso semanal para Ultra y Mochi "
        "no exceda las 12-15 horas por persona.\n"
        "5. Formato: Documento Markdown profesional con tablas cuantitativas de tiempos, "
        "diagrama mermaid del pipeline y "
        "citas respaldadas de mejores prácticas para vendedores de productos digitales en Canva."
    )

    s05_instructions = (
        "Eres el Director Financiero y Especialista en Monetización Digital de Orion. "
        "Tu objetivo es formalizar el entregable final S05: Estructura de Precios, "
        "Calculadora Financiera e Impuestos Etsy "
        "contrastando los 4 puntos de precio ($15, $18, $24, $28 USD) a través de los canales analizados.\n\n"
        "REQUISITOS OBLIGATORIOS Y CRITERIOS DE ACEPTACIÓN:\n"
        "1. Cascada de comisiones de Etsy: Desglosar minuciosamente la tarifa de publicación ($0.20 cada 4 meses), "
        "la comisión por transacción (6.5%) y la tarifa de procesamiento de pagos (3.0% + "
        "$0.25). Demostrar márgenes netos >82% individual y >85% bundle.\n"
        "2. Punto de equilibrio (Break-even): Calcular el volumen mensual exacto de ventas requerido para amortizar "
        "Canva Pro ($12.99/mes), eRank/Marmalead ($5.99/mes) y herramientas complementarias.\n"
        "3. Tratamiento fiscal internacional: Analizar la recaudación automática de Sales "
        "Tax en EE.UU. y EU VAT en Europa "
        "bajo el rol de Marketplace Facilitator de Etsy, contrastándolo con el modelo "
        "Merchant of Record (MoR) de Lemon Squeezy "
        "y la recaudación directa en Stan Store / Shopify.\n"
        "4. Matriz comparativa multicanal: Integrar la tabla con Etsy, Creative Market "
        "(50% split), Stan Store ($29/mes + 2.9%+$0.30), "
        "Shopify ($39/mes + 2.9%+$0.30) y Lemon Squeezy (5% + $0.50).\n"
        "5. El reporte debe enlazar y referenciar el artefacto complementario 'calculadora_comisiones_multicanal.csv'."
    )

    s06_instructions = (
        "Eres un Especialista en Inteligencia de Mercado y Estrategia Estacional de Orion. "
        "Tu objetivo es formalizar el entregable final S06: Estacionalidad e Índices de Bodas por Trimestre en EE.UU. "
        "para optimizar el calendario de publicaciones y crianza genética de la tienda Etsy.\n\n"
        "REQUISITOS OBLIGATORIOS Y CRITERIOS DE ACEPTACIÓN:\n"
        "1. Temporada de compromisos (Engagement Season - Q4/Q1): Cuantificar el pico de "
        "compras entre Acción de Gracias "
        "y San Valentín (Noviembre a Febrero), donde se produce el 40% de las propuestas de matrimonio en EE.UU.\n"
        "2. Ventana de compra (Lead Time): Mapear con precisión los tiempos de compra de "
        "las novias (Save the Date con 6-8 meses "
        "de anticipación, invitación final interactiva con 8-12 semanas de anticipación).\n"
        "3. Picos de boda (Peak Season - Q2/Q3): Identificar los meses de mayor concentración de celebraciones "
        "(Septiembre, Octubre, Junio) y su correspondencia con estilos decorativos (Garden, Boho, Luxury Black Tie).\n"
        "4. Matriz de planificación anual: Diseñar la hoja de ruta que garantice el lanzamiento de nuevos diseños "
        "con al menos 2 meses de anticipación al pico de búsqueda respectivo.\n"
        "5. Poda y Bóveda de Descanso: Estrategia de desactivación de listings en Etsy "
        "antes del cobro de renovación de $0.20 "
        "al culminar la temporada de demanda activa."
    )

    s07_instructions = (
        "Eres el Especialista en Search Engine Optimization (SEO) y Algoritmos de Búsqueda de Orion. "
        "Tu objetivo es formalizar el entregable final S07: Estrategia de SEO para Etsy y Palabras Clave de Cola Larga "
        "para posicionar los sitios web de Canva en los primeros resultados orgánicos de EE.UU. y UK.\n\n"
        "REQUISITOS OBLIGATORIOS Y CRITERIOS DE ACEPTACIÓN:\n"
        "1. Banco de 50 palabras clave de cola larga: Identificar y catalogar términos "
        "específicos con alta intención de compra "
        "(ej. 'canva wedding website template', 'digital wedding invitation rsvp', "
        "'mobile wedding site hotel blocks').\n"
        "2. Fórmula matemática de títulos de Etsy (140 caracteres): Sintaxis estandarizada "
        "[Producto Principal] + [Estilo / Ocasión] + [Característica Diferencial / Editable en Canva].\n"
        "3. Banco de 13 tags obligatorios por listing: Diseñar 5 combinaciones maestras "
        "de 13 tags únicos sin repetir palabras redundantes, "
        "respetando el límite innegociable de 20 caracteres por tag impuesto por Etsy.\n"
        "4. Cumplimiento de políticas y marcas registradas: Protocolo para citar a Canva correctamente "
        "('Template for Canva' en lugar de uso indebido de marca comercial) y directrices "
        "anti-penalización del algoritmo de Etsy.\n"
        "5. El reporte debe referenciar el artefacto adjunto 'seo_50_keywords_us_uk.csv'."
    )

    s08_instructions = (
        "Eres el Especialista en Performance Marketing y Paid Media de Orion. "
        "Tu objetivo es formalizar el entregable final S08: Fundamentos de Meta Ads, Tráfico Externo y Atribución "
        "para el negocio de sitios web de boda en Canva.\n\n"
        "REQUISITOS OBLIGATORIOS Y CRITERIOS DE ACEPTACIÓN:\n"
        "1. Clusters de segmentación en EE.UU.: Definir los públicos objetivo en Meta Ads (Mujeres 22-36 años, EE.UU., "
        "estado sentimental 'Recently Engaged', intereses en Wedding Planning, Canva, Zola, Budget Weddings).\n"
        "2. Tres ángulos creativos publicitarios validados:\n"
        "   - Ángulo A (Ahorro financiero frente a papelería física): 'Why spend $1,200 on "
        "paper invites that end up in the trash?'\n"
        "   - Ángulo B (Velocidad y control logístico): 'Collect RSVPs and meal choices "
        "instantly with this Canva site.'\n"
        "   - Ángulo C (Estética de lujo high-fashion): 'The aesthetic wedding website that "
        "looks like a custom coder built it.'\n"
        "3. Política de tráfico externo hacia Etsy: Implementar el programa Etsy Share & "
        "Save (descuento del 4% en tarifas "
        "por compras vía enlace de vendedor), uso de parámetros UTM y píxeles de retargeting.\n"
        "4. Parámetros de prueba y métricas clave: Fijar presupuesto inicial controlado de $5 a $10 USD diarios, "
        "con umbrales de evaluación de CTR (>1.8%), CPC (<$0.70 USD) y ROAS objetivo (>2.5x)."
    )

    s09_instructions = (
        "Eres el Analista de Inteligencia Competitiva y Asesor de Propiedad Intelectual de Orion. "
        "Tu objetivo es formalizar el entregable final S09: Auditoría de Competidores, "
        "Protección de Marca y Protocolo DMCA "
        "para blindar las plantillas web de boda frente a prácticas caníbales en Etsy.\n\n"
        "REQUISITOS OBLIGATORIOS Y CRITERIOS DE ACEPTACIÓN:\n"
        "1. Auditoría de los 5 mayores vendedores en Etsy (incluyendo referentes como "
        "Amor Creative): Analizar rango de precios, "
        "número de páginas, calidad tipográfica y debilidades críticas (omisión de menú "
        "de banquete o formularios RSVP externos confusos).\n"
        "2. Identificación de tácticas caníbales: Clonación no autorizada de mockups, copia literal de títulos y tags, "
        "subcotización destructiva a $2 USD y reportes maliciosos de infracción.\n"
        "3. Protocolo de blindaje y defensa DMCA: Procedimiento paso a paso para "
        "interponer notificaciones formales de DMCA "
        "en el portal de propiedad intelectual de Etsy y licenciamiento estricto para uso "
        "personal del cliente en Canva.\n"
        "4. Barrera de entrada y foso defensivo (Moat): Asegurar que cada plantilla "
        "nuestra incluya las 2 secciones de alto valor "
        "que los competidores omiten (selección de platos de banquete con opciones "
        "dietéticas y bloques de hotel con códigos de tarifa grupal)."
    )

    s10_instructions = (
        "Eres el Arquitecto Principal del Sistema Genético de Orion y Staff Software Engineer. "
        "Tu objetivo es formalizar el entregable final S10: Especificación del Orion "
        "Breeding Engine y Genoma de Progenitores "
        "para automatizar la crianza procedimental de sitios web en Canva con compuerta humana.\n\n"
        "REQUISITOS OBLIGATORIOS Y CRITERIOS DE ACEPTACIÓN:\n"
        "1. Genoma de Progenitores: Formalizar los esquemas JSON de la Semilla Padre "
        "(genes estructurales: topología, secuencia de bloques, "
        "geometría de tarjetas, padding responsive <= 540px) y Semilla Madre (genes "
        "estéticos: vector cromático de 6 tokens, triada tipográfica Canva Free, textura "
        "y ornamentos).\n"
        "2. Operadores Genéticos: Operador de Crossover Uniforme (alfa=0.85 estructural "
        "padre, beta=0.85 estético madre) "
        "y Operador de Mutación Estacional (Q1 Engagement, Q2 Garden, Q3 Boho, Q4 Moody/Black Tie).\n"
        "3. Filtros Duros Pre-Fenotipo: Validación matemática de contraste WCAG AA (ratio "
        ">= 4.5:1 para cuerpo y >= 3.0:1 para títulos) "
        "y verificación estricta de la lista blanca CANVA_FREE_FONTS para erradicar cualquier elemento Canva Pro.\n"
        "4. Compuerta de aprobación humana (Human-in-the-Loop): Ficha de revisión "
        "interactiva con visualización móvil y código QR "
        "para que Ultra y Mochi aprueben o rechacen cada individuo antes de su publicación.\n"
        "5. Función de Aptitud (Fitness Score) y Ciclo de Dos Bóvedas: Bóveda de Élite "
        "(Score >= 80) para futuros reproductores "
        "y Bóveda de Descanso (Score < 35 o cambio de temporada) para evitar costos de renovación en Etsy."
    )

    return [
        WorkerStepSpec(
            step_order=1,
            code="S04",
            title="F1 - Pipeline Operativo, Flujo de Creación y Tiempos en Canva",
            target_file="10-Proyectos/Etsy_Invitaciones/final/S04_pipeline_y_tiempos.md",
            queries=[
                "canva wedding website design workflow best practices",
                "etsy digital template delivery guide pdf template link",
                "digital product creation time tracking etsy sellers",
                "canva mobile site responsive design guidelines",
            ],
            system_instructions=s04_instructions,
            min_words=400,
            csv_artifact=None,
        ),
        WorkerStepSpec(
            step_order=2,
            code="S05",
            title="F1 - Estructura de Precios, Calculadora Financiera e Impuestos Etsy",
            target_file="10-Proyectos/Etsy_Invitaciones/final/S05_precios_y_finanzas_etsy.md",
            queries=[
                "etsy seller fees breakdown 2026 digital downloads",
                "digital product sales tax marketplace facilitator us eu vat",
                "canva wedding template pricing strategy profit margin",
                "creative market stan store shopify fee comparison digital",
            ],
            system_instructions=s05_instructions,
            min_words=400,
            csv_artifact=(
                "10-Proyectos/Etsy_Invitaciones/final/calculadora_comisiones_multicanal.csv",
                calc_csv,
            ),
        ),
        WorkerStepSpec(
            step_order=3,
            code="S06",
            title="F1 - Estacionalidad e Índices de Bodas por Trimestre en EE.UU.",
            target_file="10-Proyectos/Etsy_Invitaciones/final/S06_estacionalidad_boda_eeuu.md",
            queries=[
                "us wedding season statistics engagement season trends",
                "wedding invitation purchase lead time months before wedding",
                "wedding color palette trends by season 2025 2026",
                "quarterly wedding industry demand index us uk",
            ],
            system_instructions=s06_instructions,
            min_words=400,
            csv_artifact=None,
        ),
        WorkerStepSpec(
            step_order=4,
            code="S07",
            title="F1 - Estrategia de SEO para Etsy y Palabras Clave de Cola Larga",
            target_file="10-Proyectos/Etsy_Invitaciones/final/S07_seo_etsy_keywords.md",
            queries=[
                "etsy seo algorithm 2026 title and tags optimization",
                "canva wedding website template search keywords us uk",
                "long tail keywords mobile wedding invitation rsvp",
                "etsy tag character limit 20 characters best practices",
            ],
            system_instructions=s07_instructions,
            min_words=400,
            csv_artifact=(
                "10-Proyectos/Etsy_Invitaciones/final/seo_50_keywords_us_uk.csv",
                seo_csv,
            ),
        ),
        WorkerStepSpec(
            step_order=5,
            code="S08",
            title="F1 - Fundamentos de Meta Ads, Tráfico Externo y Atribución",
            target_file="10-Proyectos/Etsy_Invitaciones/final/S08_meta_ads_y_marketing.md",
            queries=[
                "meta ads wedding industry target recently engaged us",
                "etsy share and save program fee discount external traffic",
                "instagram reels tiktok hooks for wedding digital templates",
                "meta ads benchmark cpc ctr roas digital products 2026",
            ],
            system_instructions=s08_instructions,
            min_words=400,
            csv_artifact=None,
        ),
        WorkerStepSpec(
            step_order=6,
            code="S09",
            title="F1 - Auditoría de Competidores, Protección de Marca y Protocolo DMCA",
            target_file="10-Proyectos/Etsy_Invitaciones/final/S09_competidores_y_defensa_marca.md",
            queries=[
                "etsy competitor analysis canva wedding website templates",
                "etsy dmca takedown notice digital templates copyright infringement",
                "canva template licensing personal use terms resale restrictions",
                "wedding website template competitor weaknesses gap analysis",
            ],
            system_instructions=s09_instructions,
            min_words=400,
            csv_artifact=None,
        ),
        WorkerStepSpec(
            step_order=7,
            code="S10",
            title="F2 - Especificación del Orion Breeding Engine y Genoma de Progenitores",
            target_file="10-Proyectos/Etsy_Invitaciones/final/S10_orion_breeding_engine.md",
            queries=[
                "genetic algorithm website layout generative procedural design",
                "wcag aa contrast ratio calculation relative luminance algorithm",
                "canva free font pairing wedding modern luxury editorial",
                "human in the loop genetic evolution design review interface",
            ],
            system_instructions=s10_instructions,
            min_words=400,
            csv_artifact=None,
        ),
    ]
