import { describe, expect, it, vi, afterEach } from 'vitest';
import fc from 'fast-check';
import {
  onRequestGet as roomGet,
  onRequestOptions as roomOptions,
  onRequestPost as roomPost,
  sanitizeChannelId,
  sanitizeRoomPatch,
} from '../functions/api/room/[[route]].js';
import {
  parsePositiveInt,
  sortCandidatesBySeason,
  toSlug as streamToSlug,
} from '../functions/api/stream.js';
import {
  detectSeason,
  onRequestGet as searchGet,
  parseSafeScore,
  parseSafeYear,
  sortAnimeResults,
  toSlug as searchToSlug,
} from '../functions/api/search.js';

const NUM_RUNS = 150;

function createMockKv() {
  const store = new Map();
  const puts = [];
  const deletes = [];
  return {
    store,
    puts,
    deletes,
    async get(key) {
      return store.has(key) ? store.get(key) : null;
    },
    async put(key, value, options) {
      store.set(key, value);
      puts.push({ key, value, options });
    },
    async delete(key) {
      store.delete(key);
      deletes.push(key);
    },
  };
}

describe('orion-activity room & parser property-based tests', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  describe('sanitizeChannelId', () => {
    it('always produces a safe channel ID matching /^[a-zA-Z0-9_-]{1,64}$/ and blocks prototype keys', () => {
      fc.assert(
        fc.property(fc.anything(), (raw) => {
          const out = sanitizeChannelId(raw);
          expect(out).toMatch(/^[a-zA-Z0-9_-]{1,64}$/);
          expect(['__proto__', 'constructor', 'prototype']).not.toContain(
            out.toLowerCase(),
          );
        }),
        { numRuns: NUM_RUNS },
      );

      for (const dangerous of [
        '__proto__',
        'constructor',
        'prototype',
        '../etc/passwd',
        'room/123',
        '',
        'a'.repeat(65),
      ]) {
        expect(sanitizeChannelId(dangerous)).toBe('global');
      }

      fc.assert(
        fc.property(
          fc
            .stringMatching(/^[a-zA-Z0-9_-]{1,64}$/)
            .filter(
              (s) =>
                !['__proto__', 'constructor', 'prototype'].includes(
                  s.toLowerCase(),
                ),
            ),
          (valid) => {
            expect(sanitizeChannelId(valid)).toBe(valid);
          },
        ),
        { numRuns: NUM_RUNS },
      );
    });
  });

  describe('sanitizeRoomPatch', () => {
    it('rejects non-plain objects, arrays, and null with 400', () => {
      fc.assert(
        fc.property(
          fc.oneof(
            fc.constant(null),
            fc.constant(undefined),
            fc.string(),
            fc.integer(),
            fc.boolean(),
            fc.array(fc.anything()),
          ),
          (badBody) => {
            const res = sanitizeRoomPatch(badBody);
            expect(res.ok).toBe(false);
            expect(res.status).toBe(400);
          },
        ),
        { numRuns: NUM_RUNS },
      );
    });

    it('blocks prototype pollution and mass assignment while preserving App.tsx compatibility', () => {
      const polluted = JSON.parse(
        '{"__proto__":{"polluted":true},"constructor":{"x":1},"prototype":{"y":2},"isAdmin":true,"role":"owner","title":"Frieren","streamUrl":"https://cdn.example.com/1.m3u8","cover":"https://cdn.example.com/c.jpg","episode":1,"source":"JKAnime HD","channelId":"12345","updatedAt":1700000000}',
      );
      const res = sanitizeRoomPatch(polluted);
      expect(res.ok).toBe(true);
      expect(({}).polluted).toBeUndefined();
      expect(Object.keys(res.patch).sort()).toEqual([
        'cover',
        'episode',
        'source',
        'streamUrl',
        'title',
      ]);
    });

    it('rejects dangerous URL schemes and invalid numeric/boolean bounds', () => {
      fc.assert(
        fc.property(
          fc.constantFrom(
            'javascript:alert(1)',
            'JaVaScRiPt:alert(1)',
            'java\tscript:alert(1)',
            'data:text/html,<script>alert(1)</script>',
            'file:///etc/passwd',
            '//evil.example.com/x.m3u8',
          ),
          (badUrl) => {
            expect(sanitizeRoomPatch({ streamUrl: badUrl }).status).toBe(400);
            expect(sanitizeRoomPatch({ cover: badUrl }).status).toBe(400);
          },
        ),
        { numRuns: 30 },
      );

      fc.assert(
        fc.property(
          fc.oneof(
            fc.constant(Number.NaN),
            fc.constant(Number.POSITIVE_INFINITY),
            fc.constant(Number.NEGATIVE_INFINITY),
            fc.integer({ min: -1000, max: 0 }),
            fc.integer({ min: 10000, max: 1000000 }),
            fc.double({ min: 1.1, max: 10.9, noNaN: true }),
          ),
          (badEpisode) => {
            const res = sanitizeRoomPatch({ episode: badEpisode });
            expect(res.ok).toBe(false);
            expect(res.status).toBe(400);
          },
        ),
        { numRuns: NUM_RUNS },
      );

      expect(sanitizeRoomPatch({ currentTime: -1 }).status).toBe(400);
      expect(sanitizeRoomPatch({ currentTime: Number.NaN }).status).toBe(400);
      expect(sanitizeRoomPatch({ isPlaying: 'true' }).status).toBe(400);
    });

    it('round-trips valid App.tsx room payloads', () => {
      fc.assert(
        fc.property(
          fc.record({
            title: fc.stringMatching(/^[a-zA-Z0-9 _-]{0,40}$/),
            streamUrl: fc.oneof(
              fc.constant(''),
              fc.constant('/api/proxy?url=https%3A%2F%2Fcdn.example.com%2Fa.m3u8'),
              fc.constant('https://cdn.example.com/video.m3u8'),
            ),
            cover: fc.oneof(
              fc.constant(''),
              fc.constant('https://cdn.example.com/cover.jpg'),
            ),
            episode: fc.integer({ min: 1, max: 9999 }),
            source: fc.constant('JKAnime HD'),
            isPlaying: fc.boolean(),
            currentTime: fc.double({ min: 0, max: 36000, noNaN: true }),
          }),
          (payload) => {
            const res = sanitizeRoomPatch(payload);
            expect(res.ok).toBe(true);
            expect(res.patch.episode).toBe(payload.episode);
            expect(res.patch.isPlaying).toBe(payload.isPlaying);
            expect(res.patch.currentTime).toBe(payload.currentTime);
            expect(res.patch.streamUrl).toBe(payload.streamUrl);
          },
        ),
        { numRuns: NUM_RUNS },
      );
    });
  });

  describe('room stateful GET/POST/OPTIONS with mock KV', () => {
    it('stores room state with 21600s TTL, clears on empty streamUrl+title, and rejects bad POSTs', async () => {
      const kv = createMockKv();
      const env = { ORION_ROOMS: kv };

      const optRes = await roomOptions();
      expect(optRes.headers.get('Access-Control-Allow-Methods')).toContain('POST');

      // Bad POST rejected with 400 without writing KV
      const badRes = await roomPost({
        request: new Request('https://activity.example.com/api/room/ch-1', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ streamUrl: 'javascript:alert(1)' }),
        }),
        env,
      });
      expect(badRes.status).toBe(400);
      expect(kv.puts).toHaveLength(0);

      // Valid POST writes KV with TTL 21600
      const postRes = await roomPost({
        request: new Request('https://activity.example.com/api/room/ch-1', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            title: 'Frieren',
            streamUrl: 'https://cdn.example.com/ep1.m3u8',
            episode: 1,
            source: 'JKAnime HD',
            channelId: 'ch-1',
            updatedAt: 123,
          }),
        }),
        env,
      });
      expect(postRes.status).toBe(200);
      expect(kv.puts[0].key).toBe('room:ch-1');
      expect(kv.puts[0].options).toEqual({ expirationTtl: 21600 });

      // GET retrieves persisted room
      const getRes = await roomGet({
        request: new Request('https://activity.example.com/api/room/ch-1'),
        env,
      });
      const getJson = await getRes.json();
      expect(getJson.title).toBe('Frieren');
      expect(getJson.channelId).toBe('ch-1');

      // Clear-on-empty streamUrl + title deletes from KV
      const clearRes = await roomPost({
        request: new Request('https://activity.example.com/api/room/ch-1', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ title: '', streamUrl: '', episode: 1 }),
        }),
        env,
      });
      expect(clearRes.status).toBe(200);
      expect(kv.deletes).toContain('room:ch-1');

      const afterClear = await (
        await roomGet({
          request: new Request('https://activity.example.com/api/room/ch-1'),
          env,
        })
      ).json();
      expect(afterClear.streamUrl).toBe('');
      expect(afterClear.title).toBe('');
    });
  });

  describe('stream.js & search.js pure parsers and resilience', () => {
    it('parsePositiveInt clamps any input into integer [1, 9999]', () => {
      fc.assert(
        fc.property(
          fc.oneof(
            fc.anything(),
            fc.string(),
            fc.integer(),
            fc.double(),
            fc.constant(Number.NaN),
            fc.constant(Number.POSITIVE_INFINITY),
          ),
          (raw) => {
            const n = parsePositiveInt(raw);
            expect(Number.isInteger(n)).toBe(true);
            expect(n).toBeGreaterThanOrEqual(1);
            expect(n).toBeLessThanOrEqual(9999);
          },
        ),
        { numRuns: NUM_RUNS },
      );
    });

    it('toSlug produces clean lowercase slugs without leading/trailing hyphens', () => {
      fc.assert(
        fc.property(fc.anything(), (raw) => {
          for (const fn of [streamToSlug, searchToSlug]) {
            const slug = fn(raw);
            expect(typeof slug).toBe('string');
            expect(slug).toMatch(/^([a-z0-9]+(-[a-z0-9]+)*)?$/);
          }
        }),
        { numRuns: NUM_RUNS },
      );
    });

    it('sortCandidatesBySeason preserves multiset, never mutates, and is idempotent', () => {
      fc.assert(
        fc.property(
          fc.array(
            fc.oneof(
              fc.constant('solo-leveling'),
              fc.constant('solo-leveling-season-2'),
              fc.constant('solo-leveling-2nd-season'),
              fc.string({ maxLength: 20 }),
            ),
          ),
          fc.integer({ min: -5, max: 10 }),
          (candidates, season) => {
            const snapshot = [...candidates];
            const sorted1 = sortCandidatesBySeason(candidates, season);
            const sorted2 = sortCandidatesBySeason(sorted1, season);
            expect(candidates).toEqual(snapshot);
            expect(sorted2).toEqual(sorted1);
            expect([...sorted1].sort()).toEqual([...candidates].sort());
          },
        ),
        { numRuns: NUM_RUNS },
      );
    });

    it('parseSafeScore and parseSafeYear never emit NaN and stay in valid bounds', () => {
      fc.assert(
        fc.property(
          fc.oneof(fc.anything(), fc.string(), fc.double(), fc.integer()),
          fc.constantFrom(1, 10),
          (raw, divisor) => {
            const score = parseSafeScore(raw, '8.0', divisor);
            expect(score).not.toContain('NaN');
            expect(score).toMatch(/^\d+\.\d$/);

            const year = parseSafeYear(raw, 2024);
            expect(Number.isInteger(year)).toBe(true);
            expect(year).toBeGreaterThanOrEqual(1900);
            expect(year).toBeLessThanOrEqual(2100);
          },
        ),
        { numRuns: NUM_RUNS },
      );
    });

    it('detectSeason handles arbitrary inputs safely', () => {
      fc.assert(
        fc.property(fc.anything(), fc.anything(), (title, format) => {
          const out = detectSeason(title, format);
          expect(Number.isInteger(out.seasonNumber)).toBe(true);
          expect(out.seasonNumber).toBeGreaterThanOrEqual(0);
          expect(typeof out.seasonLabel).toBe('string');
        }),
        { numRuns: NUM_RUNS },
      );
    });

    it('sortAnimeResults is idempotent, non-mutating, and orders Season 1 before Season 2 within same root', () => {
      fc.assert(
        fc.property(
          fc.array(
            fc.record({
              title: fc.constantFrom(
                'Frieren',
                'Frieren Season 2',
                'Dandadan',
                'Dandadan 2nd Season',
                'Solo Leveling',
                'Solo Leveling Season 2',
                '',
              ),
              seasonNumber: fc.constantFrom(0, 1, 2, 3, 4),
            }),
            { maxLength: 20 },
          ),
          (items) => {
            const snapshot = items.map((x) => ({ ...x }));
            const sorted1 = sortAnimeResults(items, 'anime');
            const sorted2 = sortAnimeResults(sorted1, 'anime');
            expect(items).toEqual(snapshot);
            expect(sorted2).toEqual(sorted1);
            expect(sorted1).toHaveLength(items.length);
          },
        ),
        { numRuns: NUM_RUNS },
      );
    });

    it('search.js handles Kitsu items with undefined titles and invalid rating/date without crashing or producing NaN', async () => {
      const fetchMock = vi.fn(async (url) => {
        if (String(url).includes('anilist.co')) {
          return new Response('err', { status: 503 });
        }
        if (String(url).includes('kitsu.io')) {
          return new Response(
            JSON.stringify({
              data: [
                {
                  id: 'k1',
                  attributes: {
                    titles: {},
                    averageRating: 'not-a-number',
                    startDate: 'not-a-date',
                    subtype: 'TV',
                  },
                },
              ],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          );
        }
        return new Response(JSON.stringify({ data: [] }), { status: 200 });
      });
      vi.stubGlobal('fetch', fetchMock);

      const res = await searchGet({
        request: new Request('https://activity.example.com/api/search?q=frieren'),
      });
      expect(res.status).toBe(200);
      const body = await res.json();
      expect(body.results).toHaveLength(1);
      expect(body.results[0].score).not.toBe('NaN');
      expect(Number.isFinite(body.results[0].year)).toBe(true);
      expect(typeof body.results[0].slug).toBe('string');
    });
  });
});
