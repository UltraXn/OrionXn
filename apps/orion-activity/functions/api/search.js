// Cloudflare Pages Function - Live Anime Search Proxy for Discord Activity
// Powered by AniList GraphQL with Multi-Season Mapping, Romaji Slugs & Fallback Engines (Kitsu & Jikan)

const SEASON_INTENT_REGEX =
  /season\s*\d|temporada\s*\d|\b\d+(nd|rd|th)\b|\bpart\s*\d/i;

export function toSlug(s) {
  if (typeof s !== 'string') return '';
  return s
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/(^-|-$)/g, '');
}

export function detectSeason(titleText, format) {
  const fullTitle =
    typeof titleText === 'string' ? titleText.toLowerCase() : '';
  const fmt = typeof format === 'string' ? format.toUpperCase() : '';

  if (
    fullTitle.includes('season 4') ||
    fullTitle.includes('4th season') ||
    fullTitle.includes('season iv') ||
    fullTitle.includes('part 4')
  ) {
    return { seasonNumber: 4, seasonLabel: 'Temporada 4' };
  }
  if (
    fullTitle.includes('season 3') ||
    fullTitle.includes('3rd season') ||
    fullTitle.includes('season iii') ||
    fullTitle.includes('part 3')
  ) {
    return { seasonNumber: 3, seasonLabel: 'Temporada 3' };
  }
  if (
    fullTitle.includes('season 2') ||
    fullTitle.includes('2nd season') ||
    fullTitle.includes('season ii') ||
    fullTitle.includes('part 2') ||
    fullTitle.includes('2da temporada')
  ) {
    return { seasonNumber: 2, seasonLabel: 'Temporada 2' };
  }
  if (fmt === 'MOVIE') {
    return { seasonNumber: 0, seasonLabel: 'Película' };
  }
  if (fmt === 'OVA' || fmt === 'SPECIAL') {
    return { seasonNumber: 0, seasonLabel: 'OVA / Especial' };
  }
  return { seasonNumber: 1, seasonLabel: 'Temporada 1' };
}

export function parseSafeScore(raw, fallback = '8.0', divisor = 1) {
  const safeFallback = typeof fallback === 'string' ? fallback : '8.0';
  if (typeof raw !== 'number' && typeof raw !== 'string') return safeFallback;
  if (raw === '') return safeFallback;

  const num = typeof raw === 'number' ? raw : Number.parseFloat(raw);
  if (!Number.isFinite(num) || num <= 0) return safeFallback;

  const safeDivisor = Number.isFinite(divisor) && divisor > 0 ? divisor : 1;
  const scaled = Math.min(10, Math.max(0, num / safeDivisor));
  return scaled.toFixed(1);
}

export function parseSafeYear(raw, fallback = 2024) {
  const safeFallback =
    Number.isInteger(fallback) && fallback >= 1900 && fallback <= 2100
      ? fallback
      : 2024;

  if (typeof raw === 'number') {
    return Number.isInteger(raw) && raw >= 1900 && raw <= 2100
      ? raw
      : safeFallback;
  }

  if (typeof raw === 'string') {
    const trimmed = raw.trim();
    if (!trimmed) return safeFallback;
    if (/^\d{4}$/.test(trimmed)) {
      const y = Number.parseInt(trimmed, 10);
      if (y >= 1900 && y <= 2100) return y;
    }
    const parsed = new Date(trimmed);
    const year = parsed.getUTCFullYear();
    if (Number.isInteger(year) && year >= 1900 && year <= 2100) {
      return year;
    }
  }

  return safeFallback;
}

function getFranchiseRoot(title) {
  if (typeof title !== 'string') return '';
  return title
    .toLowerCase()
    .replace(
      /season\s*\d+|temporada\s*\d+|\b\d+(nd|rd|th)\b|part\s*\d+|-arise[^-]*/gi,
      '',
    )
    .replace(/[^a-z0-9]+/g, ' ')
    .trim();
}

export function sortAnimeResults(results, query = '') {
  const list = Array.isArray(results) ? [...results] : [];
  if (
    list.length <= 1 ||
    (typeof query === 'string' && SEASON_INTENT_REGEX.test(query))
  ) {
    return list;
  }

  // Assign deterministic group order per distinct root so comparator is transitive & antisymmetric
  const firstIndexByRoot = new Map();
  const keyed = list.map((item, originalIndex) => {
    const root = getFranchiseRoot(item?.title || item?.romajiTitle || '');
    if (root && !firstIndexByRoot.has(root)) {
      firstIndexByRoot.set(root, originalIndex);
    }
    const groupOrder = root ? firstIndexByRoot.get(root) : originalIndex;
    const sn = item?.seasonNumber;
    const seasonRank = sn === 1 ? 0 : typeof sn === 'number' && sn > 1 ? sn : 99;

    return { item, groupOrder, seasonRank, originalIndex };
  });

  keyed.sort(
    (a, b) =>
      a.groupOrder - b.groupOrder ||
      a.seasonRank - b.seasonRank ||
      a.originalIndex - b.originalIndex,
  );

  return keyed.map((entry) => entry.item);
}

export async function onRequestGet(context) {
  const url = new URL(context.request.url);
  const query =
    url.searchParams.get('q') || url.searchParams.get('query') || '';

  if (!query.trim()) {
    return new Response(JSON.stringify({ results: [] }), {
      headers: {
        'Content-Type': 'application/json',
        'Access-Control-Allow-Origin': '*',
      },
    });
  }

  const debugLogs = [];
  const browserHeaders = {
    'User-Agent':
      'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    Accept: 'application/json',
  };

  // 1. Primary Engine: AniList GraphQL
  try {
    const graphqlQuery = `
      query ($search: String) {
        Page(page: 1, perPage: 16) {
          media(search: $search, type: ANIME, sort: [SEARCH_MATCH, POPULARITY_DESC]) {
            id
            title {
              romaji
              english
              native
            }
            synonyms
            season
            seasonYear
            format
            episodes
            status
            averageScore
            coverImage {
              large
              medium
            }
            genres
            description
            relations {
              edges {
                relationType
                node {
                  id
                  title {
                    romaji
                    english
                  }
                  format
                  seasonYear
                  episodes
                }
              }
            }
          }
        }
      }
    `;

    const res = await fetch('https://graphql.anilist.co', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'application/json',
        'User-Agent': browserHeaders['User-Agent'],
      },
      body: JSON.stringify({
        query: graphqlQuery,
        variables: { search: query.trim() },
      }),
    });

    if (res.ok) {
      const json = await res.json();
      const mediaList = json.data?.Page?.media || [];

      if (mediaList.length > 0) {
        const mapped = mediaList.map((item) => {
          const romajiSlug = toSlug(item.title?.romaji);
          const englishSlug = toSlug(item.title?.english);
          const { seasonNumber, seasonLabel } = detectSeason(
            `${item.title?.english || ''} ${item.title?.romaji || ''}`,
            item.format,
          );

          return {
            id: item.id,
            title: item.title?.english || item.title?.romaji || '',
            romajiTitle: item.title?.romaji || '',
            englishTitle: item.title?.english || '',
            originalTitle: item.title?.native || '',
            synonyms: (item.synonyms || []).slice(0, 5),
            image: item.coverImage?.large || item.coverImage?.medium || '',
            episodes: item.episodes || 12,
            score: parseSafeScore(item.averageScore, '8.5', 10),
            year: parseSafeYear(item.seasonYear, 2024),
            format: item.format || 'TV',
            seasonNumber,
            seasonLabel,
            synopsis: item.description
              ? item.description.replace(/<[^>]*>?/gm, '').slice(0, 180) + '...'
              : '',
            genres: (item.genres || []).slice(0, 3),
            slug: romajiSlug || englishSlug,
            englishSlug: englishSlug || romajiSlug,
            relations: (item.relations?.edges || [])
              .filter((e) =>
                ['SEQUEL', 'PREQUEL', 'SIDE_STORY'].includes(e.relationType),
              )
              .map((e) => ({
                id: e.node?.id,
                relationType: e.relationType,
                title: e.node?.title?.english || e.node?.title?.romaji || '',
                romajiTitle: e.node?.title?.romaji || '',
                slug: toSlug(e.node?.title?.romaji),
                year: parseSafeYear(e.node?.seasonYear, 2024),
                format: e.node?.format,
                episodes: e.node?.episodes,
              })),
          };
        });

        const results = sortAnimeResults(mapped, query);

        return new Response(JSON.stringify({ results }), {
          headers: {
            'Content-Type': 'application/json',
            'Access-Control-Allow-Origin': '*',
          },
        });
      } else {
        debugLogs.push('AniList 200 but 0 media items');
      }
    } else {
      const txt = await res.text();
      debugLogs.push(`AniList HTTP ${res.status}: ${txt.slice(0, 150)}`);
    }
  } catch (err) {
    debugLogs.push(`AniList Fetch Exception: ${err.message}`);
  }

  // 2. Secondary Engine: Kitsu API
  try {
    const kitsuRes = await fetch(
      `https://kitsu.io/api/edge/anime?filter[text]=${encodeURIComponent(query.trim())}&page[limit]=12`,
      {
        headers: {
          Accept: 'application/vnd.api+json',
          'Content-Type': 'application/vnd.api+json',
          'User-Agent': browserHeaders['User-Agent'],
        },
      },
    );
    if (kitsuRes.ok) {
      const kData = await kitsuRes.json();
      if (kData.data && kData.data.length > 0) {
        const mapped = kData.data.map((item, idx) => {
          const attr = item.attributes || {};
          const title =
            attr.titles?.en || attr.canonicalTitle || attr.titles?.en_jp || '';
          const romaji = attr.titles?.en_jp || attr.canonicalTitle || title;
          const slug = toSlug(romaji || title);
          const { seasonNumber, seasonLabel } = detectSeason(
            title,
            attr.subtype,
          );

          return {
            id: item.id || idx,
            title,
            romajiTitle: romaji,
            englishTitle: attr.titles?.en || title,
            originalTitle: attr.titles?.ja_jp || '',
            synonyms: attr.abbreviatedTitles || [],
            image:
              attr.posterImage?.large ||
              attr.posterImage?.medium ||
              attr.posterImage?.original ||
              '',
            episodes: attr.episodeCount || 12,
            score: parseSafeScore(attr.averageRating, '8.0', 10),
            year: parseSafeYear(attr.startDate, 2024),
            format: attr.subtype?.toUpperCase() || 'TV',
            seasonNumber,
            seasonLabel,
            synopsis: attr.synopsis?.slice(0, 180) || '',
            genres: ['Anime'],
            slug,
            englishSlug: toSlug(title) || slug,
            relations: [],
          };
        });

        const results = sortAnimeResults(mapped, query);

        return new Response(JSON.stringify({ results }), {
          headers: {
            'Content-Type': 'application/json',
            'Access-Control-Allow-Origin': '*',
          },
        });
      } else {
        debugLogs.push('Kitsu 200 but 0 items');
      }
    } else {
      debugLogs.push(`Kitsu HTTP ${kitsuRes.status}`);
    }
  } catch (kErr) {
    debugLogs.push(`Kitsu Fetch Exception: ${kErr.message}`);
  }

  // 3. Tertiary Engine: Jikan API (MyAnimeList v4)
  try {
    const jikanRes = await fetch(
      `https://api.jikan.moe/v4/anime?q=${encodeURIComponent(query.trim())}&limit=10&sfw=true`,
      {
        headers: browserHeaders,
      },
    );
    if (jikanRes.ok) {
      const jData = await jikanRes.json();
      if (jData.data && jData.data.length > 0) {
        const mapped = jData.data.map((item) => {
          const title = item.title_english || item.title || '';
          const romaji = item.title || title;
          const romajiSlug = toSlug(item.title);
          const englishSlug = toSlug(item.title_english || item.title);
          const { seasonNumber, seasonLabel } = detectSeason(
            `${title} ${romaji}`,
            item.type,
          );

          return {
            id: item.mal_id,
            title,
            romajiTitle: romaji,
            englishTitle: item.title_english || title,
            originalTitle: item.title_japanese || '',
            synonyms: item.title_synonyms || [],
            image:
              item.images?.webp?.large_image_url ||
              item.images?.jpg?.large_image_url ||
              '',
            episodes: item.episodes || 12,
            score: parseSafeScore(item.score, '8.2', 1),
            year: parseSafeYear(item.year ?? item.aired?.from, 2024),
            format: item.type?.toUpperCase() || 'TV',
            seasonNumber,
            seasonLabel,
            synopsis: item.synopsis ? item.synopsis.slice(0, 180) + '...' : '',
            genres: (item.genres || []).map((g) => g.name).slice(0, 3),
            slug: romajiSlug || englishSlug,
            englishSlug: englishSlug || romajiSlug,
            relations: [],
          };
        });

        const results = sortAnimeResults(mapped, query);

        return new Response(JSON.stringify({ results }), {
          headers: {
            'Content-Type': 'application/json',
            'Access-Control-Allow-Origin': '*',
          },
        });
      } else {
        debugLogs.push('Jikan 200 but 0 items');
      }
    } else {
      debugLogs.push(`Jikan HTTP ${jikanRes.status}`);
    }
  } catch (jErr) {
    debugLogs.push(`Jikan Fetch Exception: ${jErr.message}`);
  }

  return new Response(JSON.stringify({ results: [], debugLogs }), {
    headers: {
      'Content-Type': 'application/json',
      'Access-Control-Allow-Origin': '*',
    },
  });
}
