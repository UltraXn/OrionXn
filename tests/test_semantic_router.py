from router.semantic_router import SemanticIntentRouter


def test_semantic_router_routes_known_intents():
    router = SemanticIntentRouter()
    assert router.route("mandame un mensaje privado al discord") == "twitch_dm"
    assert router.route("recomiendame unos audifonos gamer baratos") == "hardware_deals"
    assert router.route("hola orion como va todo") == "casual_chat"


def test_semantic_router_returns_none_for_unknown():
    router = SemanticIntentRouter()
    assert router.route("xyz123 nonsensical query blabla") is None
