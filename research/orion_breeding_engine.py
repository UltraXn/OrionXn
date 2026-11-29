"""Orion Breeding Engine.

Algorithmic module for procedural design breeding, genetic recombination,
WCAG contrast auto-correction, Canva Free font whitelisting, and fitness score evaluation.
"""

from __future__ import annotations

import colorsys
import hashlib
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

CANVA_FREE_FONTS: Dict[str, str] = {
    # Whitelist of verified Canva Free fonts
    "Playfair Display": "Playfair Display",
    "Cormorant Garamond": "Cormorant Garamond",
    "Cinzel": "Cinzel",
    "Cinzel Decorative": "Cinzel Decorative",
    "Bodoni FLF": "Bodoni FLF",
    "Great Vibes": "Great Vibes",
    "Alex Brush": "Alex Brush",
    "Montserrat": "Montserrat",
    "Lato": "Lato",
    "DM Sans": "DM Sans",
    "Libre Baskerville": "Libre Baskerville",
    "Alice": "Alice",
    "Pinyon Script": "Pinyon Script",
    # Known Canva Pro / paid font fallbacks
    "Pro Luxury Serif Paid": "Playfair Display",
    "Canva Pro Serif": "Playfair Display",
    "Canva Pro Script": "Great Vibes",
    "Canva Pro Sans": "Montserrat",
    "Canva Pro Bodoni": "Bodoni FLF",
    "Canva Pro Calligraphy": "Alex Brush",
}

SEASONAL_MUTATION_VECTORS: Dict[str, Dict[str, Any]] = {
    "Q1_Engagement": {
        "name": "Q1 Engagement Season",
        "window": "Jan-Mar",
        "niche": "Save The Date anticipado y bodas urbanas de primavera",
        "palette": {
            "bgCanvas": "#FAF7F2",
            "surfaceCard": "#FFFFFF",
            "textHeading": "#2C2A29",
            "textBody": "#4A4744",
            "accent": "#D4AF37",
            "border": "#E5DFD5",
        },
        "font_triad": {
            "display": "Bodoni FLF",
            "editorial": "Cormorant Garamond",
            "body": "Montserrat",
        },
        "texture": "linen",
        "ornament": "monogram_seal",
    },
    "Q2_Garden": {
        "name": "Q2 Garden & Spring",
        "window": "Apr-Jun",
        "niche": "Bodas al aire libre, viñedos e islas",
        "palette": {
            "bgCanvas": "#F4F7F4",
            "surfaceCard": "#FFFFFF",
            "textHeading": "#2D3E30",
            "textBody": "#3D4E40",
            "accent": "#7B9E87",
            "border": "#D5DFD7",
        },
        "font_triad": {
            "display": "Playfair Display",
            "editorial": "Cormorant Garamond",
            "body": "Lato",
        },
        "texture": "deckle_edge",
        "ornament": "botanical_olive_branch_svg",
    },
    "Q3_Boho": {
        "name": "Q3 Summer & Destination Boho",
        "window": "Jul-Sep",
        "niche": "Destination weddings y escapadas boho",
        "palette": {
            "bgCanvas": "#FAF4EE",
            "surfaceCard": "#FFFFFF",
            "textHeading": "#4A2818",
            "textBody": "#5C3D2E",
            "accent": "#C47345",
            "border": "#E8D8CC",
        },
        "font_triad": {
            "display": "Cinzel",
            "editorial": "Alex Brush",
            "body": "DM Sans",
        },
        "texture": "woven_linen_texture",
        "ornament": "minimalist_line_divider",
    },
    "Q4_Moody": {
        "name": "Q4 Gothic Romantic & Black Tie",
        "window": "Oct-Dec",
        "niche": "Bodas de etiqueta rigurosa, galas de invierno y bodas de otoño",
        "palette": {
            "bgCanvas": "#1E1D1A",
            "surfaceCard": "#1E1D1A",
            "textHeading": "#F5EFEB",
            "textBody": "#DDD6CE",
            "accent": "#C5A059",
            "border": "#3E3A35",
        },
        "font_triad": {
            "display": "Cinzel Decorative",
            "editorial": "Playfair Display",
            "body": "Montserrat",
        },
        "texture": "matte_velvet",
        "ornament": "vintage_flourish_corner_svg",
    },
}


@dataclass
class StructuralGene:
    id: str
    topology: str
    container_radius: int
    sections: List[str]
    max_container_width: int = 540
    mobile_padding_px: int = 20


@dataclass
class AestheticGene:
    id: str
    palette: Dict[str, str]
    font_triad: Dict[str, str]
    texture: str
    ornament: str
    season: str


@dataclass
class DesignOrganism:
    dna_id: str
    father_seed_id: str
    mother_seed_id: str
    structural: StructuralGene
    aesthetic: AestheticGene
    generation: int
    wcag_body_ratio: float
    wcag_heading_ratio: float
    fitness_score: float = 0.0
    status: str = "draft"


def _parse_hex_rgb(hex_code: str) -> Tuple[int, int, int]:
    clean = hex_code.strip().lstrip("#")
    if len(clean) == 3:
        clean = "".join(c * 2 for c in clean)
    if len(clean) != 6:
        raise ValueError(f"Invalid hex color: {hex_code}")
    return int(clean[:2], 16), int(clean[2:4], 16), int(clean[4:6], 16)


def _relative_luminance(r: int, g: int, b: int) -> float:
    def _channel_lum(c: int) -> float:
        v = c / 255.0
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    r_lin = _channel_lum(r)
    g_lin = _channel_lum(g)
    b_lin = _channel_lum(b)
    return 0.2126 * r_lin + 0.7152 * g_lin + 0.0722 * b_lin


def check_wcag_contrast(hex_fg: str, hex_bg: str) -> float:
    """Compute WCAG 2.1 contrast ratio between two hex colors."""
    r_fg, g_fg, b_fg = _parse_hex_rgb(hex_fg)
    r_bg, g_bg, b_bg = _parse_hex_rgb(hex_bg)
    l1 = _relative_luminance(r_fg, g_fg, b_fg)
    l2 = _relative_luminance(r_bg, g_bg, b_bg)
    lighter = max(l1, l2)
    darker = min(l1, l2)
    ratio = (lighter + 0.05) / (darker + 0.05)
    return round(ratio, 2)


def _step_lightness(cur_lightness: float, go_dark: bool) -> float:
    """Avanza la luminosidad HSL un paso hacia oscuro o claro dentro de [0.0, 1.0]."""
    return max(0.0, cur_lightness - 0.01) if go_dark else min(1.0, cur_lightness + 0.01)


def _hsl_to_hex(hue: float, saturation: float, lightness: float) -> str:
    """Convierte componentes HSL a formato hex string."""
    r, g, b = colorsys.hls_to_rgb(hue, lightness, saturation)
    return f"#{round(r * 255):02X}{round(g * 255):02X}{round(b * 255):02X}"


def _should_darken(hue: float, sat: float, bg_hexes: List[str]) -> bool:
    """Determina si la dirección óptima de contraste es hacia oscuro o claro."""
    dark_c = min(check_wcag_contrast(_hsl_to_hex(hue, sat, 0.0), bg) for bg in bg_hexes)
    light_c = min(check_wcag_contrast(_hsl_to_hex(hue, sat, 1.0), bg) for bg in bg_hexes)
    return dark_c >= light_c


def _adjust_color_for_contrast(hex_color: str, bg_hexes: List[str], target_ratio: float) -> str:
    """Iteratively adjust HSL lightness until WCAG contrast against all backgrounds reaches target_ratio."""
    if all(check_wcag_contrast(hex_color, bg) >= target_ratio for bg in bg_hexes):
        return hex_color

    r, g, b = _parse_hex_rgb(hex_color)
    hue, cur_l, sat = colorsys.rgb_to_hls(r / 255.0, g / 255.0, b / 255.0)
    go_dark = _should_darken(hue, sat, bg_hexes)
    best_hex = hex_color

    for _ in range(100):
        cur_l = _step_lightness(cur_l, go_dark)
        step_hex = _hsl_to_hex(hue, sat, cur_l)
        if min(check_wcag_contrast(step_hex, bg) for bg in bg_hexes) >= target_ratio:
            return step_hex
        best_hex = step_hex
        if cur_l <= 0.0 or cur_l >= 1.0:
            break

    return best_hex


def ensure_wcag_palette(
    palette: Dict[str, str],
    min_body_ratio: float = 4.5,
    min_heading_ratio: float = 3.0,
) -> Dict[str, str]:
    """Correct palette lightness to guarantee WCAG AA contrast for textBody and textHeading."""
    new_palette = dict(palette)
    bg_candidates = [
        new_palette[k] for k in ["surfaceCard", "surface_card", "bgCanvas", "bg_canvas"] if k in new_palette
    ] or ["#FFFFFF"]

    body_keys = [k for k in ["textBody", "text_body", "body_text"] if k in new_palette]
    for k in body_keys:
        new_palette[k] = _adjust_color_for_contrast(new_palette[k], bg_candidates, min_body_ratio)

    heading_keys = [
        k for k in ["textHeading", "text_heading", "heading_text", "textPrimary", "text_primary"] if k in new_palette
    ]
    for k in heading_keys:
        new_palette[k] = _adjust_color_for_contrast(new_palette[k], bg_candidates, min_heading_ratio)

    return new_palette


def _match_role_fallback_font(role: str, font_lower: str) -> str:
    """Selecciona la mejor fuente Canva Free según estilo semántico y rol."""
    if any(w in font_lower for w in ["script", "calligraphy", "brush", "vibes", "handwriting"]):
        return "Great Vibes"
    if any(w in font_lower for w in ["sans", "gothic", "lato", "dm"]):
        return "Montserrat"
    if any(w in font_lower for w in ["bodoni", "cinzel"]):
        return "Bodoni FLF" if "bodoni" in font_lower else "Cinzel"
    if any(w in font_lower for w in ["serif", "garamond", "editorial", "luxury", "roman", "baskerville"]):
        return "Playfair Display" if role == "display" else "Cormorant Garamond"
    default_role_fonts = {
        "display": "Playfair Display",
        "editorial": "Cormorant Garamond",
        "body": "Montserrat",
    }
    return default_role_fonts.get(role, "Montserrat")


def validate_canva_free_fonts(font_triad: Dict[str, str]) -> Dict[str, str]:
    """Ensure all fonts in font_triad belong to Canva Free whitelist, replacing Pro fonts."""
    validated: Dict[str, str] = {}

    for role, font in font_triad.items():
        if font in CANVA_FREE_FONTS:
            validated[role] = CANVA_FREE_FONTS[font]
            continue

        if matched := next(
            (v for v in CANVA_FREE_FONTS.values() if v.lower() == font.lower()),
            None,
        ):
            validated[role] = matched
            continue

        validated[role] = _match_role_fallback_font(role, font.lower())

    return validated


def _build_child_structural(father: StructuralGene) -> StructuralGene:
    """Construye el gen estructural del descendiente con ancho acotado a 540px."""
    return StructuralGene(
        id=father.id,
        topology=father.topology,
        container_radius=father.container_radius,
        sections=list(father.sections),
        max_container_width=min(father.max_container_width, 540),
        mobile_padding_px=father.mobile_padding_px,
    )


def _build_child_aesthetic(mother: AestheticGene, season_target: str) -> AestheticGene:
    """Construye el gen estético mutado estacionalmente con paleta WCAG AA garantizada."""
    child_palette = ensure_wcag_palette(dict(mother.palette), min_body_ratio=4.5, min_heading_ratio=3.0)
    seasonal_data = SEASONAL_MUTATION_VECTORS.get(season_target, {})
    return AestheticGene(
        id=f"aesthetic_{mother.id}_{season_target.lower()}",
        palette=child_palette,
        font_triad=validate_canva_free_fonts(mother.font_triad),
        texture=mother.texture or seasonal_data.get("texture", "linen"),
        ornament=mother.ornament or seasonal_data.get("ornament", "minimalist_line_divider"),
        season=season_target,
    )


def _calculate_wcag_ratios(palette: Dict[str, str]) -> Tuple[float, float]:
    """Calcula los ratios mínimos de contraste WCAG para cuerpo y encabezados."""
    bgs = [palette[k] for k in ["surfaceCard", "surface_card", "bgCanvas", "bg_canvas"] if k in palette] or ["#FFFFFF"]
    body = palette.get("textBody") or palette.get("text_body") or "#000000"
    heading = palette.get("textHeading") or palette.get("text_heading") or "#000000"
    return (
        min(check_wcag_contrast(body, bg) for bg in bgs),
        min(check_wcag_contrast(heading, bg) for bg in bgs),
    )


def breed_design(
    father: StructuralGene,
    mother: AestheticGene,
    season_target: str,
    generation: int = 1,
    alpha: float = 0.85,
    beta: float = 0.85,
) -> DesignOrganism:
    """Breed a new DesignOrganism combining Father structural gene and Mother aesthetic gene."""
    structural = _build_child_structural(father)
    aesthetic = _build_child_aesthetic(mother, season_target)
    body_ratio, heading_ratio = _calculate_wcag_ratios(aesthetic.palette)

    dna_hash = hashlib.sha256(
        f"{father.id}_{mother.id}_{season_target}_{generation}_{structural.max_container_width}".encode()
    ).hexdigest()[:10]

    return DesignOrganism(
        dna_id=f"dna_gen{generation}_{father.id}_x_{mother.id}_{dna_hash}",
        father_seed_id=father.id,
        mother_seed_id=mother.id,
        structural=structural,
        aesthetic=aesthetic,
        generation=generation,
        wcag_body_ratio=body_ratio,
        wcag_heading_ratio=heading_ratio,
        fitness_score=0.0,
        status="draft",
    )


def compute_fitness_score(
    sales_pct: float,
    conversion_rate: float,
    favorites_pct: float,
    ctr_pct: float,
    support_penalty_pct: float = 0.0,
) -> Tuple[float, str]:
    """Compute commercial fitness score normalized against 2.2% conversion rate benchmark."""
    conv_norm = (conversion_rate / 2.2) * 100.0
    raw_score = 0.40 * sales_pct + 0.25 * conv_norm + 0.20 * favorites_pct + 0.15 * ctr_pct - 0.20 * support_penalty_pct
    score = round(max(0.0, raw_score), 2)

    if score >= 80.0:
        vault = "elite_vault"
    elif score < 35.0:
        vault = "dormant_vault"
    else:
        vault = "live"

    return score, vault


def generate_initial_camada_15() -> List[DesignOrganism]:
    """Generate the initial camada of 15 listings from 5 Master Seeds x 3 seasonal variants."""
    master_seeds = [
        StructuralGene(
            id="seed_minimalist_modern",
            topology="single_page",
            container_radius=12,
            sections=["hero", "story", "schedule", "hotels", "registry", "rsvp", "faq"],
            max_container_width=540,
            mobile_padding_px=20,
        ),
        StructuralGene(
            id="seed_floral_botanical",
            topology="editorial_split",
            container_radius=16,
            sections=["hero", "countdown", "schedule", "story", "hotels", "rsvp", "faq"],
            max_container_width=540,
            mobile_padding_px=20,
        ),
        StructuralGene(
            id="seed_luxury_black_tie",
            topology="single_page",
            container_radius=0,
            sections=["hero", "details", "schedule", "dress_code", "rsvp", "registry", "faq"],
            max_container_width=540,
            mobile_padding_px=24,
        ),
        StructuralGene(
            id="seed_gothic_romantic",
            topology="envelope_modal",
            container_radius=8,
            sections=["envelope_reveal", "hero", "timeline", "dress_code", "rsvp", "faq"],
            max_container_width=540,
            mobile_padding_px=16,
        ),
        StructuralGene(
            id="seed_boho_terracotta",
            topology="single_page",
            container_radius=24,
            sections=["hero", "story", "schedule", "location_map", "registry", "rsvp"],
            max_container_width=540,
            mobile_padding_px=20,
        ),
    ]

    seed_variant_seasons = [
        ["Q1_Engagement", "Q2_Garden", "Q4_Moody"],
        ["Q2_Garden", "Q1_Engagement", "Q3_Boho"],
        ["Q4_Moody", "Q1_Engagement", "Q3_Boho"],
        ["Q4_Moody", "Q2_Garden", "Q1_Engagement"],
        ["Q3_Boho", "Q2_Garden", "Q1_Engagement"],
    ]

    camada: List[DesignOrganism] = []

    for seed, seasons in zip(master_seeds, seed_variant_seasons, strict=False):
        for season in seasons:
            s_data = SEASONAL_MUTATION_VECTORS[season]
            mother = AestheticGene(
                id=f"mother_{seed.id}_{season.lower()}",
                palette=dict(s_data["palette"]),
                font_triad=dict(s_data["font_triad"]),
                texture=s_data["texture"],
                ornament=s_data["ornament"],
                season=season,
            )
            organism = breed_design(seed, mother, season_target=season, generation=1)
            camada.append(organism)

    return camada
