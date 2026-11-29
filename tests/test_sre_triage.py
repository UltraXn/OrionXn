from initiative.sre_triage import SreTriageEngine, SreTriageResult


def test_sre_triage_detects_oom():
    engine = SreTriageEngine()
    result = engine.analyze_logs("audio8_tts", "OutOfMemoryError: CUDA out of memory")
    assert isinstance(result, SreTriageResult)
    assert result.action == "restart"
    assert result.confidence >= 0.9
    assert "memoria" in result.reason.lower() or "memory" in result.reason.lower()


def test_sre_triage_detects_sqlite_locked():
    engine = SreTriageEngine()
    result = engine.analyze_logs("orionxn_bot", "sqlite3.OperationalError: database is locked")
    assert result.action == "wal_checkpoint"
    assert result.confidence >= 0.85


def test_sre_triage_limits_repeated_restarts():
    engine = SreTriageEngine()
    # 2 reinicios permitidos
    r1 = engine.analyze_logs("audio8_tts", "CUDA out of memory")
    engine.record_action("audio8_tts", r1)
    r2 = engine.analyze_logs("audio8_tts", "CUDA out of memory")
    engine.record_action("audio8_tts", r2)
    # Al tercer intento en menos de 1h debe bloquear el reinicio automático para evitar bucle
    r3 = engine.analyze_logs("audio8_tts", "CUDA out of memory")
    assert r3.action == "quarantine"
