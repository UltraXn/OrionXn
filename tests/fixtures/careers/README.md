# Fixtures de careers

- `linkedin_search_cards.html` y `linkedin_detail_closed.html`: copiados de
  ai-job-search (MIT, commit e16acee), `.agents/skills/linkedin-search/cli/tests/fixtures/`.
  Son extractos reales de la respuesta guest de LinkedIn capturados el 2026-07-14.
- `getonbrd_search.json`, `remotive.json`, `freehire_search.json`: escritos a mano con la
  forma documentada de cada API (no hubo red para capturarlos). Ajustados el 2026-10-22 con lo
  visto en vivo desde OCI: GetOnBrd manda ids numéricos en tags/ciudades y freehire entidades HTML. Si una API cambia de forma,
  reemplázalos por una respuesta real y ajusta el parser.
