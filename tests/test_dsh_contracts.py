"""Pruebas unitarias para contratos de disciplina agéntica DSH en OrionXn."""

from __future__ import annotations

from initiative.dsh_contracts import (
    AdmissionCandidate,
    AdmissionVerdict,
    ThreadSubscriptionRegistry,
    WorkerReport,
    evaluate_proactive_admission,
    infer_admission_flags_from_text,
)


class TestWorkerReport:
    """Pruebas para WorkerReport y el Anti-Noise Budget de DSH."""

    def test_silence_on_progress_and_dropped(self) -> None:
        report_progress = WorkerReport(
            ticket_id="T-001",
            state="progress",
            summary="Descargando dependencias y compilando binarios",
        )
        assert not report_progress.should_notify_human()
        assert report_progress.format_discord_message() == ""

        report_dropped = WorkerReport(
            ticket_id="T-002",
            state="dropped",
            summary="Cancelado por timeout de recursos",
        )
        assert not report_dropped.should_notify_human()
        assert report_dropped.format_discord_message() == ""

    def test_notification_on_ready_without_artifacts(self) -> None:
        report = WorkerReport(
            ticket_id="T-101",
            state="ready",
            summary="Módulo initiative/dsh_contracts.py completado con éxito",
        )
        assert report.should_notify_human()
        msg = report.format_discord_message()
        assert "✅ **[Tarea #T-101 Lista]**" in msg
        assert "initiative/dsh_contracts.py" in msg
        assert "Artefactos" not in msg

    def test_notification_on_ready_with_artifacts(self) -> None:
        report = WorkerReport(
            ticket_id="T-102",
            state="ready",
            summary="Refactor finalizado y testeado",
            artifacts=["initiative/dsh_contracts.py", "tests/test_dsh_contracts.py"],
        )
        assert report.should_notify_human()
        msg = report.format_discord_message()
        assert "✅ **[Tarea #T-102 Lista]**" in msg
        assert "📦 **Artefactos:**" in msg
        assert "- initiative/dsh_contracts.py" in msg
        assert "- tests/test_dsh_contracts.py" in msg

    def test_notification_on_blocked_with_human_action(self) -> None:
        report = WorkerReport(
            ticket_id="T-103",
            state="blocked",
            summary="Se requiere confirmación para modificar la base de datos de producción",
            human_action="¿Aprobamos migración destructiva en sqlite o creamos tabla sombra?",
        )
        assert report.should_notify_human()
        msg = report.format_discord_message()
        assert "⏸️ **[Tarea #T-103 Bloqueada — Acción Requerida]**" in msg
        assert "👉 **Decisión requerida:**" in msg
        assert "¿Aprobamos migración destructiva" in msg

    def test_notification_on_blocked_without_human_action(self) -> None:
        report = WorkerReport(
            ticket_id="T-104",
            state="blocked",
            summary="API rate limit alcanzado en el proveedor externo",
        )
        assert report.should_notify_human()
        msg = report.format_discord_message()
        assert "⏸️ **[Tarea #T-104 Bloqueada — Acción Requerida]**" in msg
        assert "API rate limit alcanzado" in msg
        assert "👉 **Decisión requerida:**" not in msg

    def test_notification_on_failed(self) -> None:
        report = WorkerReport(
            ticket_id="T-105",
            state="failed",
            summary="Compilación de Rust falló por conflicto de tipos en crates nativos",
        )
        assert report.should_notify_human()
        msg = report.format_discord_message()
        assert "❌ **[Tarea #T-105 Fallida]**" in msg
        assert "Compilación de Rust falló" in msg

    def test_enforce_budget_truncation(self) -> None:
        # Texto de 15 palabras
        text_15_words = " ".join([f"palabra_{i}" for i in range(15)])
        report = WorkerReport(ticket_id="T-201", state="ready", summary=text_15_words)

        # Con budget de 10 palabras debe recortar
        result = report.enforce_budget(max_words=10)
        words = result.split()
        assert len(words) == 10
        assert result.endswith("...")
        assert report.summary == result

        # Con budget holgado no debe recortar
        clean_text = "Cinco palabras en este texto"
        report2 = WorkerReport(ticket_id="T-202", state="ready", summary=clean_text)
        assert report2.enforce_budget(max_words=100) == clean_text


class TestProactiveAdmissionGate:
    """Pruebas para el Admission Gate en 2 capas y las 3 reglas de oro."""

    def test_layer1_mode_off(self) -> None:
        candidate = AdmissionCandidate(
            sender_id=123,
            is_bot=False,
            message="Implementa el fix en compactor.py",
            mode="off",
        )
        verdict = evaluate_proactive_admission(candidate)
        assert not verdict.admitted
        assert verdict.reason == "gate:mode_off"

    def test_layer1_sender_is_bot(self) -> None:
        candidate = AdmissionCandidate(
            sender_id=123,
            is_bot=True,
            message="Implementa el fix en compactor.py",
            mode="auto",
        )
        verdict = evaluate_proactive_admission(candidate)
        assert not verdict.admitted
        assert verdict.reason == "gate:sender_is_bot"

    def test_layer1_sender_not_allowed(self) -> None:
        candidate = AdmissionCandidate(
            sender_id=999,
            is_bot=False,
            message="Implementa el fix en compactor.py",
            mode="auto",
        )
        allowed = {101, 102, 103}
        verdict = evaluate_proactive_admission(candidate, allowed_senders=allowed)
        assert not verdict.admitted
        assert verdict.reason == "gate:sender_not_allowed"

    def test_layer1_observe_only(self) -> None:
        candidate = AdmissionCandidate(
            sender_id=101,
            is_bot=False,
            message="Implementa el fix en compactor.py",
            mode="observe",
        )
        verdict = evaluate_proactive_admission(candidate)
        assert not verdict.admitted
        assert verdict.reason == "gate:observe_only"

    def test_layer2_missing_concrete_repo_target(self) -> None:
        # Petición de cambio pero sin target concreto
        candidate = AdmissionCandidate(
            sender_id=101,
            is_bot=False,
            message="Arregla el problema urgente ahora mismo",
        )
        admitted, reason = evaluate_proactive_admission(candidate)
        assert not admitted
        assert reason == "rejected:missing_pillar_concrete_repo_target"

    def test_layer2_missing_explicit_change_intent_vague_complaint(self) -> None:
        # Menciona archivo pero es una queja vaga sin verbo de cambio
        candidate = AdmissionCandidate(
            sender_id=101,
            is_bot=False,
            message="El compactor.py está súper lento y me parece que anda mal",
        )
        admitted, reason = evaluate_proactive_admission(candidate)
        assert not admitted
        assert reason == "rejected:missing_pillar_explicit_change_intent"

    def test_layer2_missing_settled_direction_open_debate(self) -> None:
        # Menciona archivo y cambio, pero tiene dudas abiertas de diseño
        candidate = AdmissionCandidate(
            sender_id=101,
            is_bot=False,
            message="Implementa el compactor.py pero no sé si hacerlo en sqlite, ¿qué opinas?",
        )
        admitted, reason = evaluate_proactive_admission(candidate)
        assert not admitted
        assert reason == "rejected:missing_pillar_settled_technical_direction"

    def test_layer2_admitted_three_pillars_spanish(self) -> None:
        candidate = AdmissionCandidate(
            sender_id=101,
            is_bot=False,
            message="Por favor implementa los contratos en initiative/dsh_contracts.py",
        )
        verdict = evaluate_proactive_admission(candidate)
        assert isinstance(verdict, AdmissionVerdict)
        assert verdict.admitted
        assert verdict.reason == "admitted:three_pillars_met"

    def test_layer2_admitted_three_pillars_english(self) -> None:
        candidate = AdmissionCandidate(
            sender_id=101,
            is_bot=False,
            message="Fix the race condition in memory_engine right away",
        )
        admitted, reason = evaluate_proactive_admission(candidate)
        assert admitted
        assert reason == "admitted:three_pillars_met"

    def test_layer2_explicit_candidate_flags_override(self) -> None:
        # Mensaje simple sin detalles pero con flags explícitos en candidate
        candidate = AdmissionCandidate(
            sender_id=101,
            is_bot=False,
            message="Avanza con el plan",
            has_concrete_repo_target=True,
            has_explicit_change_intent=True,
            has_settled_technical_direction=True,
        )
        verdict = evaluate_proactive_admission(candidate)
        assert verdict.admitted
        assert verdict.reason == "admitted:three_pillars_met"


class TestInferAdmissionFlags:
    """Pruebas del analizador heurístico infer_admission_flags_from_text."""

    def test_empty_and_whitespace(self) -> None:
        assert infer_admission_flags_from_text("") == (False, False, False)
        assert infer_admission_flags_from_text("   \n\t  ") == (False, False, False)

    def test_pure_inquiry_detection(self) -> None:
        # "¿Cómo se implementa...?" no es una orden de ejecución activa
        has_target, has_intent, has_dir = infer_admission_flags_from_text("¿Cómo se implementa el compactor.py?")
        assert has_target
        assert not has_intent
        assert has_dir


class TestThreadSubscriptionRegistry:
    """Pruebas para ThreadSubscriptionRegistry y enrutamiento directo."""

    def test_subscription_and_active_ticket(self) -> None:
        registry = ThreadSubscriptionRegistry()
        thread_id = 998877

        assert registry.get_active_ticket(thread_id) is None
        assert not registry.is_subscribed(thread_id)
        registry.subscribe(thread_id, "TICKET-501", metadata={"author": "nero"})
        assert registry.is_subscribed(thread_id)

        assert registry.get_active_ticket(thread_id) == "TICKET-501"

    def test_append_events_lifecycle(self) -> None:
        registry = ThreadSubscriptionRegistry()
        thread_id = 112233

        # Fallo al agregar evento en hilo no suscrito
        assert not registry.append_thread_event(thread_id, "nero", "primer mensaje")
        assert registry.get_thread_events(thread_id) == []

        # Suscripción y append de eventos
        registry.subscribe(thread_id, "TICKET-502")
        assert registry.append_thread_event(thread_id, "nero", "avanza con el refactor")
        assert registry.append_thread_event(thread_id, "orion", "ejecutando tests")

        events = registry.get_thread_events(thread_id)
        assert len(events) == 2
        assert events[0]["author"] == "nero"
        assert events[0]["content"] == "avanza con el refactor"
        assert events[1]["author"] == "orion"
        assert "timestamp" in events[0]

    def test_unsubscribe_on_ticket_closed(self) -> None:
        registry = ThreadSubscriptionRegistry()
        thread_id = 445566
        registry.subscribe(thread_id, "TICKET-503")
        registry.append_thread_event(thread_id, "nero", "mensaje previo al cierre")

        # Cierre y desuscripción
        assert registry.unsubscribe(thread_id)
        # Unsubscribe de nuevo en hilo inactivo devuelve False
        assert not registry.unsubscribe(thread_id)

        # Ticket activo es None
        assert registry.get_active_ticket(thread_id) is None

        # Ya no acepta nuevos eventos
        assert not registry.append_thread_event(thread_id, "nero", "mensaje tardío")

        # Historial previo sigue accesible para auditoría
        events = registry.get_thread_events(thread_id)
        assert len(events) == 1
        assert events[0]["content"] == "mensaje previo al cierre"

    def test_multi_thread_isolation_and_clear(self) -> None:
        registry = ThreadSubscriptionRegistry()
        registry.subscribe(101, "T-101")
        registry.subscribe(102, "T-102")

        assert registry.get_active_ticket(101) == "T-101"
        assert registry.get_active_ticket(102) == "T-102"

        registry.clear()
        assert registry.get_active_ticket(101) is None
        assert registry.get_active_ticket(102) is None
