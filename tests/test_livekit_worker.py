from voice_engine.livekit_worker import LiveKitVoiceWorker


def test_livekit_worker_initialization():
    worker = LiveKitVoiceWorker(room_name="test_room")
    assert worker.room_name == "test_room"
    assert worker.is_running is False


def test_livekit_worker_start_and_stop_lifecycle():
    import asyncio

    async def _test():
        worker = LiveKitVoiceWorker(room_name="test_room")
        await worker.start()
        assert worker.is_running is True
        await worker.stop()
        assert worker.is_running is False

    asyncio.run(_test())
