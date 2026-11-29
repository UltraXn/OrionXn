// Cloudflare Pages Function - Direct Anime Stream Resolver (Universal JKAnime HD Engine)
// Multi-candidate slug resolution with deep DOM isolation and navbar false-positive filtering

const SEASON_2_REGEX =
  /(season-2|2nd-season|-2nd|-season-ii|-part-2|-2|arise-from-the-shadow)/i;

export function parsePositiveInt(raw, fallback = 1, max = 9999) {
  const safeMax = Number.isInteger(max) && max >= 1 ? max : 9999;
  const safeFallback =
    Number.isInteger(fallback) && fallback >= 1
      ? Math.min(fallback, safeMax)
      : 1;

  if (raw === null || raw === undefined) return safeFallback;

  let parsed = Number.NaN;
  if (typeof raw === 'number') {
    parsed = Number.isFinite(raw) ? Math.trunc(raw) : Number.NaN;
  } else if (typeof raw === 'string') {
    const trimmed = raw.trim();
    if (!trimmed) return safeFallback;
    parsed = Number.parseInt(trimmed, 10);
  }

  if (!Number.isFinite(parsed) || Number.isNaN(parsed)) return safeFallback;
  if (parsed < 1) return safeFallback;
  return Math.min(parsed, safeMax);
}

export function toSlug(s) {
  if (typeof s !== 'string') return '';
  return s
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/(^-|-$)/g, '');
}

export function sortCandidatesBySeason(candidates, seasonParam) {
  const season = parsePositiveInt(seasonParam, 1);
  const list = Array.from(candidates || []);

  const rankOf = (slug) => {
    const isS2 = SEASON_2_REGEX.test(typeof slug === 'string' ? slug : '');
    if (season === 2) return isS2 ? 0 : 1;
    if (season === 1) return isS2 ? 1 : 0;
    return 0;
  };

  return list
    .map((slug, index) => ({ slug, rank: rankOf(slug), index }))
    .sort((a, b) => a.rank - b.rank || a.index - b.index)
    .map((entry) => entry.slug);
}

export async function onRequestGet(context) {
  const url = new URL(context.request.url);
  const title = url.searchParams.get('title') || '';
  const episode = parsePositiveInt(url.searchParams.get('episode'), 1);
  const slugParam = url.searchParams.get('slug') || '';
  const romajiParam = url.searchParams.get('romaji') || '';
  const seasonParam = parsePositiveInt(url.searchParams.get('season'), 1);

  const headers = {
    'User-Agent':
      'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    Referer: 'https://jkanime.net/',
  };

  const ignoreSlugs = new Set([
    'buscar',
    'horario',
    'top',
    'directorio',
    'genero',
    'tipo',
    'estado',
    'notificaciones',
    'guardado',
    'historial',
    'comunidad',
    'perfil',
    'configuracion',
    'dash',
    'usuario',
    'login',
    'registro',
    'panel',
    'admin',
    'app',
    'aplicacion',
    'politicas',
    'dmca',
    'privacidad',
    'terminos',
    'contacto',
    'pedidos',
    'estrenos',
    'assets',
    'img',
    'css',
    'js',
    'favicon.ico',
    'index.php',
  ]);

  const cleanTitle = title.replace(/\s+\d+$/, '').trim();
  const candidates = new Set();

  // 1. Search JKAnime for real catalog slugs based on Title & Romaji
  const searchQueries = [];
  if (cleanTitle) searchQueries.push(cleanTitle);
  if (romajiParam && romajiParam.toLowerCase() !== cleanTitle.toLowerCase()) {
    searchQueries.push(romajiParam);
  }

  for (const q of searchQueries) {
    try {
      const cleanQ = q.toLowerCase().replace(/\s+/g, '_');
      const searchUrl = `https://jkanime.net/buscar/${encodeURIComponent(cleanQ)}/`;
      const searchResp = await fetch(searchUrl, { headers });
      if (searchResp.ok) {
        const searchHtml = await searchResp.text();

        // 1a. Prioritize extracting slugs from .anime__item cards (exact matches)
        const itemMatches = [
          ...searchHtml.matchAll(
            /<div class="anime__item"[^>]*>[\s\S]*?href="https:\/\/jkanime\.net\/([a-zA-Z0-9_-]+)\/?"/g,
          ),
        ];
        for (const m of itemMatches) {
          const s = m[1]?.trim();
          if (s && !ignoreSlugs.has(s)) {
            candidates.add(s);
          }
        }

        // 1b. Fallback: match any valid jkanime slug excluding ignored routes
        if (candidates.size === 0) {
          const allSlugs = [
            ...searchHtml.matchAll(
              /href="https:\/\/jkanime\.net\/([a-zA-Z0-9_-]+)\/?"/g,
            ),
          ];
          for (const m of allSlugs) {
            const s = m[1]?.trim();
            if (s && !ignoreSlugs.has(s)) {
              candidates.add(s);
            }
          }
        }
      }
    } catch (_searchErr) {
      // Continue to parameter-based candidates
    }
  }

  // 2. Add explicit candidates from query parameters
  if (slugParam && !ignoreSlugs.has(slugParam)) {
    candidates.add(toSlug(slugParam));
  }
  if (romajiParam) candidates.add(toSlug(romajiParam));
  if (cleanTitle) candidates.add(toSlug(cleanTitle));

  // Season-specific candidate variants
  if (seasonParam > 1) {
    const baseSlug = toSlug(slugParam || romajiParam || cleanTitle);
    if (baseSlug) {
      candidates.add(`${baseSlug}-season-${seasonParam}`);
      candidates.add(`${baseSlug}-${seasonParam}nd-season`);
      candidates.add(`${baseSlug}-${seasonParam}rd-season`);
      candidates.add(`${baseSlug}-${seasonParam}th-season`);
      candidates.add(`${baseSlug}-${seasonParam}`);
      candidates.add(`${baseSlug}-part-${seasonParam}`);
    }
  }

  // 3. Sort candidate slugs by season affinity
  const sortedCandidates = sortCandidatesBySeason(candidates, seasonParam);

  // 4. Test Candidate Slugs & Extract Direct HLS (.m3u8) Stream
  for (const slug of sortedCandidates) {
    if (!slug || ignoreSlugs.has(slug)) continue;

    try {
      const epUrl = `https://jkanime.net/${slug}/${episode}/`;
      const epResp = await fetch(epUrl, { headers });
      if (!epResp.ok) continue;

      const epHtml = await epResp.text();
      const jkplayers = epHtml.match(
        /https:\/\/jkanime\.net\/jkplayer\/[^\s"'<>]+/g,
      );
      if (!jkplayers || jkplayers.length === 0) continue;

      for (const playerUrl of jkplayers) {
        try {
          const pResp = await fetch(playerUrl, {
            headers: { ...headers, Referer: epUrl },
          });
          if (pResp.ok) {
            const pHtml = await pResp.text();
            const m3u8Match = pHtml.match(
              /https?:\/\/[^\s"'<>]+\.m3u8[^\s"'<>]*/,
            );
            if (m3u8Match) {
              return new Response(
                JSON.stringify({
                  success: true,
                  title: `${cleanTitle || slug} - Episodio ${episode}`,
                  streamUrl: m3u8Match[0],
                  pageUrl: epUrl,
                  episode: episode,
                  source: 'JKAnime HD',
                  slug: slug,
                }),
                {
                  headers: {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*',
                  },
                },
              );
            }
          }
        } catch (_pe) {
          // Try next player
        }
      }
    } catch (_epErr) {
      // Try next candidate slug
    }
  }

  return new Response(
    JSON.stringify({
      success: false,
      error: `No se pudo encontrar el stream de ${cleanTitle || slugParam} Ep. ${episode}`,
    }),
    {
      status: 404,
      headers: {
        'Content-Type': 'application/json',
        'Access-Control-Allow-Origin': '*',
      },
    },
  );
}
