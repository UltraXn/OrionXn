import { describe, expect, it, vi, afterEach } from 'vitest';
import fc from 'fast-check';
import {
  onRequest,
  rewriteM3u8Playlist,
  validateProxyTargetUrl,
} from '../functions/api/proxy.js';

const NUM_RUNS = 120;

describe('orion-activity /api/proxy adversarial SSRF & M3U8 hardening', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('rejects disallowed HTTP methods with 405 without calling fetch', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch');

    await fc.assert(
      fc.asyncProperty(
        fc.constantFrom('POST', 'PUT', 'DELETE', 'PATCH'),
        async (method) => {
          const req = new Request(
            'https://activity.example.com/api/proxy?url=https://example.com/v.m3u8',
            { method },
          );
          const res = await onRequest({ request: req });
          expect(res.status).toBe(405);
          expect(res.headers.get('Allow')).toContain('GET');
        },
      ),
      { numRuns: 20 },
    );

    for (const forbidden of ['TRACE', 'CONNECT']) {
      const res = await onRequest({
        request: {
          url: 'https://activity.example.com/api/proxy?url=https://example.com/v.m3u8',
          method: forbidden,
        },
      });
      expect(res.status).toBe(405);
    }

    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('handles OPTIONS preflight cleanly with CORS headers', async () => {
    const req = new Request('https://activity.example.com/api/proxy', {
      method: 'OPTIONS',
    });
    const res = await onRequest({ request: req });
    expect(res.status).toBe(204);
    expect(res.headers.get('Access-Control-Allow-Origin')).toBe('*');
  });

  it('returns 400 on missing or malformed URLs', () => {
    fc.assert(
      fc.property(
        fc.oneof(
          fc.constant(''),
          fc.constant('   '),
          fc.constant('not-a-url'),
          fc.constant('://missing-scheme.com'),
          fc.constant('https://example.com/\nnewline'),
          fc.constant('https://example.com/\x00null'),
        ),
        (badUrl) => {
          const result = validateProxyTargetUrl(badUrl);
          expect(result.ok).toBe(false);
          expect(result.status).toBe(400);
        },
      ),
      { numRuns: NUM_RUNS },
    );
  });

  it('blocks non-http(s) schemes and embedded credentials with 403', () => {
    fc.assert(
      fc.property(
        fc.constantFrom(
          'file',
          'ftp',
          'javascript',
          'data',
          'gopher',
          'ws',
          'wss',
        ),
        fc.domain(),
        (scheme, host) => {
          const res = validateProxyTargetUrl(`${scheme}://${host}/stream.m3u8`);
          expect(res.ok).toBe(false);
          expect(res.status).toBe(403);
        },
      ),
      { numRuns: NUM_RUNS },
    );

    fc.assert(
      fc.property(
        fc.stringMatching(/^[a-z0-9]{1,10}$/),
        fc.stringMatching(/^[a-z0-9]{1,10}$/),
        fc.domain(),
        (user, pass, host) => {
          const res1 = validateProxyTargetUrl(
            `https://${user}:${pass}@${host}/a.m3u8`,
          );
          const res2 = validateProxyTargetUrl(`http://${user}@${host}/a.m3u8`);
          const res3 = validateProxyTargetUrl(`http://@${host}/a.m3u8`);
          expect(res1.ok).toBe(false);
          expect(res1.status).toBe(403);
          expect(res2.ok).toBe(false);
          expect(res2.status).toBe(403);
          expect(res3.ok).toBe(false);
          expect(res3.status).toBe(403);
        },
      ),
      { numRuns: NUM_RUNS },
    );
  });

  it('blocks loopback, RFC1918, link-local/metadata, CGNAT, ULA, and internal domains', () => {
    const loopbackIp = fc
      .tuple(fc.integer({ min: 0, max: 255 }), fc.integer({ min: 0, max: 255 }), fc.integer({ min: 0, max: 255 }))
      .map(([b, c, d]) => `127.${b}.${c}.${d}`);
    const rfc10 = fc
      .tuple(fc.integer({ min: 0, max: 255 }), fc.integer({ min: 0, max: 255 }), fc.integer({ min: 0, max: 255 }))
      .map(([b, c, d]) => `10.${b}.${c}.${d}`);
    const rfc172 = fc
      .tuple(fc.integer({ min: 16, max: 31 }), fc.integer({ min: 0, max: 255 }), fc.integer({ min: 0, max: 255 }))
      .map(([b, c, d]) => `172.${b}.${c}.${d}`);
    const rfc192 = fc
      .tuple(fc.integer({ min: 0, max: 255 }), fc.integer({ min: 0, max: 255 }))
      .map(([c, d]) => `192.168.${c}.${d}`);
    const linkLocal = fc
      .tuple(fc.integer({ min: 0, max: 255 }), fc.integer({ min: 0, max: 255 }))
      .map(([c, d]) => `169.254.${c}.${d}`);
    const cgnat = fc
      .tuple(fc.integer({ min: 64, max: 127 }), fc.integer({ min: 0, max: 255 }), fc.integer({ min: 0, max: 255 }))
      .map(([b, c, d]) => `100.${b}.${c}.${d}`);
    const thisNet = fc
      .tuple(fc.integer({ min: 0, max: 255 }), fc.integer({ min: 0, max: 255 }), fc.integer({ min: 0, max: 255 }))
      .map(([b, c, d]) => `0.${b}.${c}.${d}`);

    const privateHost = fc.oneof(
      loopbackIp,
      rfc10,
      rfc172,
      rfc192,
      linkLocal,
      cgnat,
      thisNet,
      fc.constantFrom(
        'localhost',
        'sub.localhost',
        'localhost.',
        '0.0.0.0',
        '[::1]',
        '[::]',
        '[fe80::1]',
        '[febf::1234]',
        '[fc00::1]',
        '[fd12:3456:789a::1]',
        '[::ffff:127.0.0.1]',
        '[::ffff:169.254.169.254]',
        '[::ffff:10.0.0.1]',
        '[::ffff:7f00:1]',
        'metadata.google.internal',
        'redis.internal',
        'printer.local',
        'printer.local.',
        '2130706433',
        '2130706433.',
        '0x7f000001',
        '0x7f000001.',
        '0177.0.0.1',
        '0177.0.0.1.',
        '0x7f.0.0.1',
        '167772161', // 10.0.0.1 decimal
        '2852039166', // 169.254.169.254 decimal
      ),
    );

    fc.assert(
      fc.property(
        fc.constantFrom('http', 'https'),
        privateHost,
        fc.option(fc.integer({ min: 1, max: 65535 }), { nil: undefined }),
        (scheme, host, port) => {
          const portSuffix = port ? `:${port}` : '';
          const url = `${scheme}://${host}${portSuffix}/latest/meta-data/`;
          const res = validateProxyTargetUrl(url);
          expect(res.ok).toBe(false);
          expect(res.status).toBe(403);
        },
      ),
      { numRuns: 250 },
    );
  });

  it('onRequest returns 403 for SSRF targets without invoking fetch', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch');
    const ssrfUrls = [
      'http://127.0.0.1:8080/secret',
      'http://169.254.169.254/latest/meta-data/',
      'http://[::ffff:127.0.0.1]/admin',
      'http://2130706433/admin',
      'http://0x7f000001/admin',
      'http://0177.0.0.1/admin',
      'http://metadata.google.internal/computeMetadata/v1/',
    ];

    for (const target of ssrfUrls) {
      const req = new Request(
        `https://activity.example.com/api/proxy?url=${encodeURIComponent(target)}`,
      );
      const res = await onRequest({ request: req });
      expect(res.status).toBe(403);
    }

    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('allows valid public http/https URLs', () => {
    fc.assert(
      fc.property(
        fc.constantFrom('http', 'https'),
        fc.constantFrom(
          'cdn.example.com',
          'media.jkanime.net',
          '93.184.216.34',
          '8.8.8.8',
          '[2606:4700:4700::1111]',
        ),
        fc.stringMatching(/^[a-zA-Z0-9/_-]{1,24}$/),
        (scheme, host, path) => {
          const res = validateProxyTargetUrl(`${scheme}://${host}/${path}.m3u8`);
          expect(res.ok).toBe(true);
        },
      ),
      { numRuns: NUM_RUNS },
    );
  });

  it('rewrites safe M3U8 child URLs (case-insensitive HTTP/HTTPS and relative) while blocking unsafe SSRF bounces', () => {
    const baseUrl = 'https://cdn.example.com/hls/master/';

    fc.assert(
      fc.property(
        fc.constantFrom('http', 'HTTP', 'https', 'HTTPS'),
        fc.constantFrom(
          'http://127.0.0.1/pwn.ts',
          'http://169.254.169.254/latest/meta-data/',
          'http://[::1]/secret.ts',
          'http://0x7f000001/secret.ts',
          'file:///etc/passwd',
          'javascript:alert(1)',
          '//10.0.0.1/internal.ts',
          'http://service.internal/key',
        ),
        (scheme, unsafeUrl) => {
          const playlist = [
            '#EXTM3U',
            `#EXT-X-KEY:METHOD=AES-128,URI="${scheme}://cdn.example.com/keys/k1.key"`,
            `#EXT-X-KEY:METHOD=AES-128,URI="${unsafeUrl}"`,
            '#EXTINF:6.0,',
            'seg-001.ts',
            '#EXTINF:6.0,',
            `${scheme}://cdn.example.com/hls/master/seg-002.ts`,
            '#EXTINF:6.0,',
            unsafeUrl,
          ].join('\n');

          const rewritten = rewriteM3u8Playlist(playlist, baseUrl);

          expect(rewritten).toContain(
            `URI="/api/proxy?url=${encodeURIComponent(`${scheme.toLowerCase()}://cdn.example.com/keys/k1.key`)}"`,
          );
          expect(rewritten).toContain(
            `/api/proxy?url=${encodeURIComponent('https://cdn.example.com/hls/master/seg-001.ts')}`,
          );
          expect(rewritten).toContain(
            `/api/proxy?url=${encodeURIComponent(`${scheme.toLowerCase()}://cdn.example.com/hls/master/seg-002.ts`)}`,
          );
          expect(rewritten).not.toContain(unsafeUrl);
          expect(rewritten).not.toContain(encodeURIComponent(unsafeUrl));
        },
      ),
      { numRuns: NUM_RUNS },
    );
  });
});
