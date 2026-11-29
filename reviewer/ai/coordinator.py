"""Coordinador de subagentes por módulo para diffs mayores a 100 k tokens (§9.1 de docs/judgment_day_ai_design.md).

Implementa:
1. Estimación simple de tokens (chars // 4).
2. Agrupación de archivos por módulo o paquete (cogs/, navigator/, careers/, root).
3. Lanzamiento concurrente de subagentes por grupo (con tope individual de 100 k tokens).
4. Deduplicación cruzada de problemas entre distintos grupos.
5. Tope duro de máx 6 subagentes (~600 k tokens) con priorización de rutas críticas y líneas añadidas.
6. Registro de archivos no revisados en el Walkthrough unificado cuando se excede la capacidad.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from . import runner
from .backends import AgyBackend, OmniRouteBackend, ReviewBackend
from .context import ContextBuilder, find_modified_symbols
from .diff import FileDiff, parse_diff
from .review import ReviewCache, ReviewPass, deduplicate_and_rank_findings
from .rules import JudgmentRules, load_judgment_rules
from .runner import ReviewResult
from .schema import ReviewFinding
from .walkthrough import generate_walkthrough


def estimate_tokens(text: str) -> int:
    """Estimación simple de tokens (~4 caracteres por token)."""
    return len(text) // 4


def group_files_by_module(file_diffs: list[FileDiff]) -> dict[str, list[FileDiff]]:
    """Agrupa archivos por módulo o carpeta de primer nivel."""
    groups: dict[str, list[FileDiff]] = {}

    for fd in file_diffs:
        norm_path = fd.path.replace("\\", "/").strip("/")
        parts = norm_path.split("/")
        module_name = parts[0] if len(parts) > 1 else "root"
        groups.setdefault(module_name, []).append(fd)

    return groups


class ReviewCoordinator:
    """Coordinador de subagentes para diffs de gran escala (>100 k tokens)."""

    def __init__(
        self,
        repo_root: Path | None = None,
        rules: JudgmentRules | None = None,
        max_tokens_budget: int = 100_000,
        max_subagents: int = 6,
        cache: ReviewCache | None = None,
        model_id: str = "omniroute",
        deep: bool = False,
        db_path: Path | None = None,
    ):
        self.repo_root = Path(repo_root) if repo_root is not None else Path.cwd()
        self.rules = rules or load_judgment_rules(self.repo_root)
        self.max_tokens_budget = max_tokens_budget
        self.max_subagents = max_subagents
        self.cache = cache
        self.model_id = model_id
        self.deep = deep
        if db_path is None and (self.repo_root / "hermes_memory.db").is_file():
            self.db_path = self.repo_root / "hermes_memory.db"
        else:
            self.db_path = Path(db_path) if db_path is not None else None

    def _score_group(self, module_name: str, diffs: list[FileDiff]) -> tuple[int, int]:
        """Calcula prioridad del grupo: (es_ruta_critica, lineas_añadidas)."""
        has_critical = 0
        added_lines = 0

        for fd in diffs:
            # Comprobar si coincide con alguna regla de path_instructions
            if any(
                instr.get("path") and self.rules.is_ignored(fd.path) is False for instr in self.rules.path_instructions
            ):
                for instr in self.rules.path_instructions:
                    pat = str(instr.get("path", ""))
                    if pat and (pat.startswith(module_name) or module_name in pat):
                        has_critical = 1
                        break

            for hunk in fd.hunks:
                added_lines += len(hunk.added_lines())

        return has_critical, added_lines

    async def _review_module_group(
        self,
        diffs: list[FileDiff],
        backend: ReviewBackend,
        deterministic_findings: list[dict[str, Any]] | None,
        verify_skeptical: bool,
        db_path: Path | None = None,
    ) -> tuple[list[ReviewFinding], list[str]]:
        """Ejecuta un subagente de revisión para un grupo específico de archivos."""
        builder = ContextBuilder(repo_root=self.repo_root, rules=self.rules, db_path=db_path)
        pass_runner = ReviewPass(
            backend=backend,
            cache=self.cache,
            model_id=self.model_id,
            verify_skeptical=verify_skeptical,
        )

        group_findings: list[ReviewFinding] = []
        unreviewed: list[str] = []
        spent_tokens = 0

        # §9.1: cada subagente tiene su propio tope (max_tokens_budget). Primero los archivos con más líneas
        # nuevas; al agotar el tope, el resto queda listado como no revisado.
        ordered = sorted(diffs, key=lambda d: sum(len(h.added_lines()) for h in d.hunks), reverse=True)
        for fd in ordered:
            rel_path = fd.path
            if self.rules.is_ignored(rel_path):
                continue
            if spent_tokens >= self.max_tokens_budget:
                unreviewed.append(rel_path)
                continue

            local_path = self.repo_root / rel_path
            if local_path.is_file():
                try:
                    post_content = local_path.read_text(encoding="utf-8", errors="replace")
                except Exception:
                    post_content = ""
            else:
                post_content = ""

            modified_symbols = None
            if rel_path.endswith(".py") and post_content:
                modified_symbols = find_modified_symbols(post_content, fd.hunks)

            # Recorre el repo, lee archivos y consulta SQLite: fuera del event loop
            ctx = await asyncio.to_thread(
                builder.build_file_context,
                file_diff=fd,
                post_content=post_content,
                deterministic_findings=deterministic_findings,
            )
            spent_tokens += estimate_tokens(ctx.render())

            try:
                findings = await pass_runner.review_file(
                    file_context=ctx,
                    hunks=fd.hunks,
                    content=post_content,
                    modified_symbols=modified_symbols,
                )
                group_findings.extend(findings)
            except Exception:
                unreviewed.append(rel_path)

        return group_findings, unreviewed

    async def review_diff(
        self,
        diff_text: str,
        backend: ReviewBackend | None = None,
        deterministic_findings: list[dict[str, Any]] | None = None,
        verify_skeptical: bool = True,
        db_path: Path | None = None,
        deep: bool | None = None,
    ) -> ReviewResult:
        """Coordina la revisión del diff entero particionando en subagentes si supera el presupuesto."""
        if not diff_text.strip():
            return ReviewResult(walkthrough=None, findings=[], counts={}, has_blocking=False)

        effective_deep = deep if deep is not None else self.deep
        backend_instance = (AgyBackend() if effective_deep else OmniRouteBackend()) if backend is None else backend

        effective_db_path = Path(db_path) if db_path is not None else self.db_path
        if effective_db_path is None and (self.repo_root / "hermes_memory.db").is_file():
            effective_db_path = self.repo_root / "hermes_memory.db"

        total_tokens = estimate_tokens(diff_text)

        file_diffs = parse_diff(diff_text)
        active_diffs = [fd for fd in file_diffs if not self.rules.is_ignored(fd.path)]

        # 1. Si no excede el presupuesto normal, delegar a run_review directo
        if total_tokens <= self.max_tokens_budget:
            return await runner.run_review(
                repo_root=self.repo_root,
                diff_text=diff_text,
                backend=backend_instance,
                rules=self.rules,
                cache=self.cache,
                deterministic_findings=deterministic_findings,
                verify_skeptical=verify_skeptical,
                model_id=self.model_id,
                deep=effective_deep,
                db_path=effective_db_path,
            )

        # 2. Particionar archivos en grupos por módulo
        groups = group_files_by_module(active_diffs)
        unreviewed_files: list[str] = []

        # 3. Aplicar tope duro de máximo 6 subagentes (§9.1)
        if len(groups) > self.max_subagents:
            scored_groups = sorted(
                groups.items(),
                key=lambda item: self._score_group(item[0], item[1]),
                reverse=True,
            )
            selected_items = scored_groups[: self.max_subagents]
            dropped_items = scored_groups[self.max_subagents :]

            groups = dict(selected_items)
            for _, dropped_diffs in dropped_items:
                unreviewed_files.extend(fd.path for fd in dropped_diffs)

        # 4. Lanzar un subagente por grupo en paralelo
        tasks = [
            self._review_module_group(
                diffs=diffs,
                backend=backend_instance,
                deterministic_findings=deterministic_findings,
                verify_skeptical=verify_skeptical,
                db_path=effective_db_path,
            )
            for diffs in groups.values()
        ]

        group_results = await asyncio.gather(*tasks)

        # 5. Juntar y deduplicar problemas entre grupos (§9.1)
        # El mismo problema reportado por dos subagentes (p. ej. una firma rota y sus llamadores en otro grupo)
        # se reconoce por contenido; los ids son por archivo y no sirven para cruzar grupos.
        all_findings: list[ReviewFinding] = []
        seen: set[tuple[str, str, str]] = set()

        for f_list, unrev in group_results:
            unreviewed_files.extend(unrev)
            for f in f_list:
                key = (f.category, " ".join(f.title.lower().split()), " ".join(f.evidence.split()))
                if key in seen:
                    continue
                seen.add(key)
                all_findings.append(f)

        clean_findings = deduplicate_and_rank_findings(
            all_findings,
            deterministic_findings=deterministic_findings,
            max_per_file=6,
            max_per_review=25,
        )

        # 6. Generar Walkthrough unificado (§9.1)
        reviewed_diffs = [fd for diffs in groups.values() for fd in diffs]
        try:
            wt = await generate_walkthrough(
                file_diffs=reviewed_diffs,
                findings=clean_findings,
                backend=backend_instance,
                unreviewed_files=unreviewed_files,
            )
        except Exception:
            wt = None

        return ReviewResult(
            walkthrough=wt,
            findings=clean_findings,
            unreviewed_files=unreviewed_files,
        )
