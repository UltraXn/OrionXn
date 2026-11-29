"""Registro de comandos de prefijo de DealsCog: sin nombres ni alias duplicados."""

from discord.ext import commands

from cogs.deals import DealsCog


def _prefix_commands():
    return [c for c in DealsCog.__cog_commands__ if isinstance(c, commands.Command)]


def test_gangas_prefijo_es_busqueda_ebay_con_componente():
    gangas = [c for c in _prefix_commands() if c.name == "gangas"]
    assert len(gangas) == 1
    assert "componente" in gangas[0].clean_params
    assert {"snipe", "remates", "glitches"} <= set(gangas[0].aliases)


def test_escaner_de_arbitraje_tiene_su_propio_comando():
    arb = [c for c in _prefix_commands() if c.name == "arbitrajes"]
    assert len(arb) == 1
    assert arb[0].clean_params == {}
    assert "ofertas" in arb[0].aliases


def test_sin_nombres_ni_alias_repetidos():
    vistos = []
    for c in _prefix_commands():
        vistos.extend([c.name, *c.aliases])
    repetidos = {n for n in vistos if vistos.count(n) > 1}
    assert not repetidos, f"Nombres/alias repetidos: {repetidos}"
