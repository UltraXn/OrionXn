import sys
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock

# Ensure orionXn root is in sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import orion_bot


class TestConversationActive(unittest.TestCase):
    def setUp(self):
        # Reset conversation state
        orion_bot.ACTIVE_CONVERSATIONS.clear()
        orion_bot.ACTIVE_CHANNEL_SESSIONS.clear()
        orion_bot.CHANNEL_RECENT_BUFFER.clear()

        self.user_id = 185179518451843072  # Killu
        self.channel_id = 1016583014056218734  # Mesa 1 (Public TextChannel)

        # Mock public channel
        self.channel = MagicMock(spec=orion_bot.discord.TextChannel)
        self.channel.id = self.channel_id
        self.channel.name = "▐💬▐▶ MESA 1"

        # Mock bot user via PropertyMock
        self.mock_user = MagicMock()
        self.mock_user.id = 1234567890
        self.mock_user.name = "OrionXn"
        self.mock_user.display_name = "OrionXn"
        self.patcher = unittest.mock.patch.object(type(orion_bot.bot), "user", new=self.mock_user)
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()

    def _create_mock_message(self, content, mentions=None, reference=None):
        msg = MagicMock(spec=orion_bot.discord.Message)
        msg.channel = self.channel
        msg.author = MagicMock()
        msg.author.id = self.user_id
        msg.author.display_name = "Killu"
        msg.author.bot = False
        msg.content = content
        msg.clean_content = content
        msg.mentions = mentions or []
        msg.reference = reference
        return msg

    def test_greeting_third_party_should_not_be_active(self):
        """Si un usuario saluda a un tercero ('hola japa'), Orion NO debe meterse."""
        now = time.time()
        # Simular sesión activa hace 60 segundos
        orion_bot.ACTIVE_CONVERSATIONS[(self.channel_id, self.user_id)] = now - 60

        msg = self._create_mock_message("hola japa")
        active = orion_bot.is_conversation_active(self.channel, self.user_id, msg.clean_content, msg)
        self.assertFalse(
            active, "Orion no debe considerar activa una conversación cuando se saluda a un tercero ('hola japa')"
        )

    def test_greeting_other_people_should_not_be_active(self):
        """Saludos a otros miembros ('buenas nacho', 'wena luca', 'oye diego') no deben activar a Orion."""
        now = time.time()
        orion_bot.ACTIVE_CONVERSATIONS[(self.channel_id, self.user_id)] = now - 30

        for phrase in ["buenas nacho", "wena luca", "oye diego", "hey andy", "hola gente", "wena cabros"]:
            msg = self._create_mock_message(phrase)
            active = orion_bot.is_conversation_active(self.channel, self.user_id, msg.clean_content, msg)
            self.assertFalse(active, f"Frase '{phrase}' no debe activar conversación pasiva con Orion")

    def test_reply_to_third_party_should_not_be_active(self):
        """Si el usuario responde (Reply) a otro usuario que no es el bot, debe ignorarse."""
        now = time.time()
        orion_bot.ACTIVE_CONVERSATIONS[(self.channel_id, self.user_id)] = now - 30

        mock_ref = MagicMock()
        mock_ref.message_id = 999888
        ref_msg = MagicMock(spec=orion_bot.discord.Message)
        ref_msg.author.id = 719965049774407710  # Otro usuario (no el bot)
        mock_ref.resolved = ref_msg

        msg = self._create_mock_message("si opino lo mismo", reference=mock_ref)
        active = orion_bot.is_conversation_active(self.channel, self.user_id, msg.clean_content, msg)
        self.assertFalse(active, "Reply a un tercero no debe activar conversación con Orion")

    def test_public_channel_timeout_should_expire_reasonably(self):
        """En canales públicos, la ventana de conversación de un usuario estándar no debe durar 15 minutos (900s)."""
        now = time.time()
        # Usuario estándar (Nivel 2); 180 segundos (3 min) es mayor que el timeout estándar (120s)
        std_user_id = 999999999999
        orion_bot.ACTIVE_CONVERSATIONS[(self.channel_id, std_user_id)] = now - 180

        msg = self._create_mock_message("cuéntame más de eso")
        active = orion_bot.is_conversation_active(self.channel, std_user_id, msg.clean_content, msg)
        self.assertFalse(
            active, "Una sesión inactiva por más de 2-3 minutos en canal público no debe considerarse activa"
        )

    def test_valid_followup_should_be_active(self):
        """Continuación legítima dentro de 30 segundos sin dirigirse a terceros debe ser activa."""
        now = time.time()
        orion_bot.ACTIVE_CONVERSATIONS[(self.channel_id, self.user_id)] = now - 30

        msg = self._create_mock_message("y qué procesador me recomiendas?")
        active = orion_bot.is_conversation_active(self.channel, self.user_id, msg.clean_content, msg)
        self.assertTrue(active, "Continuación legítima dentro de 30 segundos debe ser activa")

    def test_triangulate_bot_greetings_not_third_party(self):
        """Orion solo se llamará orion o orionxn (nunca hermes ni bot)."""
        self.assertFalse(orion_bot.is_directed_to_third_party("hola orion"))
        self.assertFalse(orion_bot.is_directed_to_third_party("oye orion"))
        self.assertFalse(orion_bot.is_directed_to_third_party("hola orionxn"))
        # Hermes y bot NO son nombres de Orion -> son considerados terceros
        self.assertTrue(orion_bot.is_directed_to_third_party("buenas hermes"))
        self.assertTrue(orion_bot.is_directed_to_third_party("hey bot"))
        # Comprobar wake word estricto
        self.assertTrue(bool(orion_bot.WAKE_WORD_REGEX.search("orion")))
        self.assertTrue(bool(orion_bot.WAKE_WORD_REGEX.search("orionxn")))
        self.assertFalse(bool(orion_bot.WAKE_WORD_REGEX.search("hermes")))
        self.assertFalse(bool(orion_bot.WAKE_WORD_REGEX.search("bot")))

    def test_triangulate_group_and_third_party_variations(self):
        """Variaciones de saludos colectivos y a terceros deben marcarse como third party."""
        self.assertTrue(orion_bot.is_directed_to_third_party("buenas tardes a todos"))
        self.assertTrue(orion_bot.is_directed_to_third_party("que tal grupo"))
        self.assertTrue(orion_bot.is_directed_to_third_party("hola gente"))
        self.assertTrue(orion_bot.is_directed_to_third_party("wena cabros"))
        self.assertTrue(orion_bot.is_directed_to_third_party("hola japa"))
        self.assertTrue(orion_bot.is_directed_to_third_party("oye carlos"))

    def test_triangulate_intervening_human_message_breaks_followup(self):
        """Si otro humano habló en el canal público entremedio, el mensaje no dirigido no debe asumirse para Orion."""
        now = time.time()
        user_active_time = now - 20
        orion_bot.ACTIVE_CONVERSATIONS[(self.channel_id, self.user_id)] = user_active_time

        # Simular que 'japa' habló en la sala después de la última interacción
        orion_bot.CHANNEL_RECENT_BUFFER[self.channel_id] = [
            {
                "id": 111222,
                "user_id": 999111,  # Japa (otro humano)
                "author": "japa",
                "content": "wena gente",
                "timestamp": user_active_time + 5,
                "is_bot": False,
            }
        ]

        msg = self._create_mock_message("dale perfecto")
        active = orion_bot.is_conversation_active(self.channel, self.user_id, msg.clean_content, msg)
        self.assertFalse(
            active, "Si otro humano habló después de la última interacción, el hilo conversacional fue roto"
        )

    def test_bare_greeting_in_public_channel_breaks_thread(self):
        """Un saludo general ('hola', 'buenas', 'wena') sin nombrar a Orion rompe el hilo previo en sala pública."""
        now = time.time()
        orion_bot.ACTIVE_CONVERSATIONS[(self.channel_id, self.user_id)] = now - 20

        msg = self._create_mock_message("hola")
        active = orion_bot.is_conversation_active(self.channel, self.user_id, msg.clean_content, msg)
        self.assertFalse(active, "Un saludo simple ('hola') en canal público no debe continuar un hilo con Orion")
        self.assertNotIn(
            (self.channel_id, self.user_id), orion_bot.ACTIVE_CONVERSATIONS, "Debe limpiar la sesión activa"
        )

    def test_broadcast_question_to_room_breaks_thread(self):
        """Preguntas abiertas a la sala ('alguien sabe si...', 'quién juega?') no son para Orion."""
        now = time.time()
        orion_bot.ACTIVE_CONVERSATIONS[(self.channel_id, self.user_id)] = now - 20

        msg = self._create_mock_message("alguien sabe si abrió el mall?")
        active = orion_bot.is_conversation_active(self.channel, self.user_id, msg.clean_content, msg)
        self.assertFalse(active, "Pregunta a la sala ('alguien sabe...') no debe continuar un hilo con Orion")
        self.assertNotIn(
            (self.channel_id, self.user_id), orion_bot.ACTIVE_CONVERSATIONS, "Debe limpiar la sesión activa"
        )

    def test_greeting_third_party_clears_session(self):
        """Saludar a un tercero ('hola japa') destruye cualquier sesión activa previa."""
        now = time.time()
        orion_bot.ACTIVE_CONVERSATIONS[(self.channel_id, self.user_id)] = now - 20

        msg = self._create_mock_message("hola japa")
        active = orion_bot.is_conversation_active(self.channel, self.user_id, msg.clean_content, msg)
        self.assertFalse(active)
        self.assertNotIn(
            (self.channel_id, self.user_id), orion_bot.ACTIVE_CONVERSATIONS, "Debe haber limpiado la sesión"
        )


if __name__ == "__main__":
    unittest.main()
