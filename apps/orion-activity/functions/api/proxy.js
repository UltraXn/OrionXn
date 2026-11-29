// Cloudflare Pages Function - Universal HLS & Media Proxy for Discord Activity CSP

const ALLOWED_METHODS = new Set(['GET', 'HEAD', 'OPTIONS']);
const CORS_HEADERS = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Methods': 'GET, HEAD, OPTIONS',
  'Access-Control-Allow-Headers': '*',
  'Access-Control-Max-Age': '86400',
};

const BLOCKED_HOSTNAMES = new Set([
  'localhost',
  'localhost.localdomain',
  'ip6-localhost',
  'ip6-loopback',
  'metadata.google.internal',
]);

function isBlockedIpv4Octets(a, b, c, d) {
  if (
    [a, b, c, d].some(
      (octet) => !Number.isInteger(octet) || octet < 0 || octet > 255,
    )
  ) {
    return true;
  }
  // 0.0.0.0/8 ("this" network)
  if (a === 0) return true;
  // 10.0.0.0/8 (RFC1918)
  if (a === 10) return true;
  // 100.64.0.0/10 (CGNAT)
  if (a === 100 && b >= 64 && b <= 127) return true;
  // 127.0.0.0/8 (Loopback)
  if (a === 127) return true;
  // 169.254.0.0/16 (Link-local / Cloud metadata)
  if (a === 169 && b === 254) return true;
  // 172.16.0.0/12 (RFC1918)
  if (a === 172 && b >= 16 && b <= 31) return true;
  // 192.0.0.0/24 (IETF protocol assignments)
  if (a === 192 && b === 0 && c === 0) return true;
  // 192.168.0.0/16 (RFC1918)
  if (a === 192 && b === 168) return true;
  // 224.0.0.0/4 (Multicast) & 240.0.0.0/4 (Reserved / Broadcast)
  if (a >= 224) return true;
  return false;
}

function parseIpv4IntPart(part) {
  if (/^0x[0-9a-f]+$/i.test(part)) {
    return Number.parseInt(part, 16);
  }
  if (/^0[0-7]+$/.test(part)) {
    return Number.parseInt(part, 8);
  }
  if (/^\d+$/.test(part)) {
    return Number.parseInt(part, 10);
  }
  return Number.NaN;
}

function tryResolveObfuscatedIpv4(hostname) {
  const parts = hostname.split('.');
  if (parts.length < 1 || parts.length > 4) return null;

  const nums = parts.map(parseIpv4IntPart);
  if (nums.some((n) => Number.isNaN(n) || n < 0)) return null;

  if (parts.length === 1) {
    const val = nums[0];
    if (val > 0xffffffff) return null;
    return [
      (val >>> 24) & 0xff,
      (val >>> 16) & 0xff,
      (val >>> 8) & 0xff,
      val & 0xff,
    ];
  }
  if (parts.length === 2) {
    const [a, rest] = nums;
    if (a > 255 || rest > 0xffffff) return null;
    return [a, (rest >>> 16) & 0xff, (rest >>> 8) & 0xff, rest & 0xff];
  }
  if (parts.length === 3) {
    const [a, b, rest] = nums;
    if (a > 255 || b > 255 || rest > 0xffff) return null;
    return [a, b, (rest >>> 8) & 0xff, rest & 0xff];
  }
  const [a, b, c, d] = nums;
  if (a > 255 || b > 255 || c > 255 || d > 255) return null;
  return [a, b, c, d];
}

function parseIpv6Groups(rawHost) {
  let addr = rawHost;
  if (addr.startsWith('[') && addr.endsWith(']')) {
    addr = addr.slice(1, -1);
  }
  if (!addr.includes(':')) return null;
  // Reject IPv6 zone IDs (e.g., fe80::1%eth0)
  if (addr.includes('%')) return null;

  // Handle embedded IPv4 tail (e.g., ::ffff:127.0.0.1)
  const lastColon = addr.lastIndexOf(':');
  const tail = addr.slice(lastColon + 1);
  let tailGroups = null;
  if (tail.includes('.')) {
    const octets = tryResolveObfuscatedIpv4(tail);
    if (!octets) return null;
    tailGroups = [
      (octets[0] << 8) | octets[1],
      (octets[2] << 8) | octets[3],
    ];
    addr = addr.slice(0, lastColon);
    if (addr.endsWith(':')) {
      addr += ':';
    }
  }

  const halves = addr.split('::');
  if (halves.length > 2) return null;

  const parseSide = (side) => {
    if (!side) return [];
    const tokens = side.split(':');
    const out = [];
    for (const tok of tokens) {
      if (!/^[0-9a-f]{1,4}$/i.test(tok)) return null;
      out.push(Number.parseInt(tok, 16));
    }
    return out;
  };

  const left = parseSide(halves[0]);
  const right = halves.length === 2 ? parseSide(halves[1]) : [];
  if (!left || !right) return null;

  const targetLen = tailGroups ? 6 : 8;
  if (halves.length === 1) {
    if (left.length !== targetLen) return null;
    return tailGroups ? [...left, ...tailGroups] : left;
  }

  const missing = targetLen - (left.length + right.length);
  if (missing < 1) return null;
  const zeros = Array.from({ length: missing }, () => 0);
  const groups = [...left, ...zeros, ...right];
  return tailGroups ? [...groups, ...tailGroups] : groups;
}

function isBlockedIpv6(rawHost) {
  const groups = parseIpv6Groups(rawHost);
  if (!groups) {
    return rawHost.includes(':') || rawHost.startsWith('[');
  }

  const allZeroExceptLast =
    groups[0] === 0 &&
    groups[1] === 0 &&
    groups[2] === 0 &&
    groups[3] === 0 &&
    groups[4] === 0;

  // ::/96 (unspecified ::, loopback ::1, deprecated IPv4-compatible ::w.x.y.z)
  if (allZeroExceptLast && groups[5] === 0) return true;

  // ::ffff:0:0/96 (IPv4-mapped IPv6 addresses)
  if (allZeroExceptLast && groups[5] === 0xffff) return true;

  // fc00::/7 (Unique Local Addresses)
  if ((groups[0] & 0xfe00) === 0xfc00) return true;

  // fe80::/10 (Link-local)
  if ((groups[0] & 0xffc0) === 0xfe80) return true;

  // ff00::/8 (Multicast)
  if ((groups[0] & 0xff00) === 0xff00) return true;

  return false;
}

function hasEmbeddedCredentialsInAuthority(rawUrl) {
  const match = /^https?:\/\/([^/?#]*)/i.exec(rawUrl);
  if (!match) return false;
  return match[1].includes('@');
}

export function validateProxyTargetUrl(rawUrl) {
  if (typeof rawUrl !== 'string') {
    return { ok: false, status: 400, reason: 'Missing target URL' };
  }

  const trimmed = rawUrl.trim();
  if (!trimmed || /[\u0000-\u001f\u007f]/.test(trimmed)) {
    return { ok: false, status: 400, reason: 'Malformed target URL' };
  }

  let parsed;
  try {
    parsed = new URL(trimmed);
  } catch {
    return { ok: false, status: 400, reason: 'Malformed target URL' };
  }

  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    return { ok: false, status: 403, reason: 'Disallowed URL scheme' };
  }

  if (
    parsed.username !== '' ||
    parsed.password !== '' ||
    hasEmbeddedCredentialsInAuthority(trimmed)
  ) {
    return {
      ok: false,
      status: 403,
      reason: 'Embedded credentials are not allowed',
    };
  }

  const normalizedHost = parsed.hostname.toLowerCase().replace(/\.+$/, '');
  if (!normalizedHost) {
    return { ok: false, status: 400, reason: 'Missing hostname' };
  }

  if (
    BLOCKED_HOSTNAMES.has(normalizedHost) ||
    normalizedHost.endsWith('.localhost') ||
    normalizedHost.endsWith('.local') ||
    normalizedHost.endsWith('.internal')
  ) {
    return { ok: false, status: 403, reason: 'Disallowed internal hostname' };
  }

  if (normalizedHost.includes(':') || normalizedHost.startsWith('[')) {
    if (isBlockedIpv6(normalizedHost)) {
      return { ok: false, status: 403, reason: 'Disallowed IPv6 address' };
    }
    return { ok: true, url: parsed };
  }

  // Reject any obfuscated numeric/hex/octal IPv4 hostname or blocked IPv4 CIDR
  const octets = tryResolveObfuscatedIpv4(normalizedHost);
  if (octets) {
    const isCanonicalDottedDecimal = /^\d{1,3}(\.\d{1,3}){3}$/.test(
      normalizedHost,
    );
    if (
      !isCanonicalDottedDecimal ||
      isBlockedIpv4Octets(octets[0], octets[1], octets[2], octets[3])
    ) {
      return { ok: false, status: 403, reason: 'Disallowed IPv4 address' };
    }
  }

  return { ok: true, url: parsed };
}

function resolveSafeChildUrl(rawChild, baseUrl) {
  if (typeof rawChild !== 'string') return null;
  const trimmed = rawChild.trim();
  if (!trimmed) return null;

  let fullUrl;
  try {
    fullUrl = /^https?:\/\//i.test(trimmed)
      ? trimmed
      : new URL(trimmed, baseUrl).toString();
  } catch {
    return null;
  }

  const validation = validateProxyTargetUrl(fullUrl);
  return validation.ok ? validation.url.toString() : null;
}

export function rewriteM3u8Playlist(text, baseUrl) {
  if (typeof text !== 'string') return '';

  const outputLines = [];
  for (const line of text.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed) {
      outputLines.push(line);
      continue;
    }

    if (trimmed.startsWith('#')) {
      if (/URI="[^"]*"/i.test(trimmed)) {
        let hasUnsafeUri = false;
        const rewrittenTag = trimmed.replace(/URI="([^"]*)"/gi, (_m, uri) => {
          const safeUri = resolveSafeChildUrl(uri, baseUrl);
          if (!safeUri) {
            hasUnsafeUri = true;
            return '';
          }
          return `URI="/api/proxy?url=${encodeURIComponent(safeUri)}"`;
        });
        if (!hasUnsafeUri) {
          outputLines.push(rewrittenTag);
        }
      } else {
        outputLines.push(line);
      }
      continue;
    }

    const safeSegment = resolveSafeChildUrl(trimmed, baseUrl);
    if (safeSegment) {
      outputLines.push(`/api/proxy?url=${encodeURIComponent(safeSegment)}`);
    }
  }

  return outputLines.join('\n');
}

export async function onRequest(context) {
  const method = (context.request.method || 'GET').toUpperCase();
  if (!ALLOWED_METHODS.has(method)) {
    return new Response('Method Not Allowed', {
      status: 405,
      headers: {
        Allow: 'GET, HEAD, OPTIONS',
        'Access-Control-Allow-Origin': '*',
      },
    });
  }

  if (method === 'OPTIONS') {
    return new Response(null, {
      status: 204,
      headers: CORS_HEADERS,
    });
  }

  const reqUrl = new URL(context.request.url);
  const targetUrl = reqUrl.searchParams.get('url');
  const validation = validateProxyTargetUrl(targetUrl);

  if (!validation.ok) {
    return new Response(validation.reason, {
      status: validation.status,
      headers: { 'Access-Control-Allow-Origin': '*' },
    });
  }

  const safeTarget = validation.url.toString();

  try {
    const headers = {
      'User-Agent':
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
      Referer: 'https://jkanime.net/',
      Accept: '*/*',
    };

    const range = context.request.headers.get('Range');
    if (range) {
      headers['Range'] = range;
    }

    const response = await fetch(safeTarget, {
      method,
      headers,
    });

    const contentType = response.headers.get('Content-Type') || '';
    const isM3u8 =
      safeTarget.toLowerCase().includes('.m3u8') ||
      contentType.toLowerCase().includes('mpegurl');

    if (isM3u8) {
      const text = await response.text();
      const baseUrl =
        safeTarget.substring(0, safeTarget.lastIndexOf('/') + 1) ||
        `${validation.url.origin}/`;
      const rewritten = rewriteM3u8Playlist(text, baseUrl);

      return new Response(rewritten, {
        status: response.status,
        headers: {
          'Content-Type': 'application/vnd.apple.mpegurl',
          'Access-Control-Allow-Origin': '*',
          'Cache-Control': 'no-cache, no-store, must-revalidate',
        },
      });
    }

    const responseHeaders = new Headers();
    responseHeaders.set('Access-Control-Allow-Origin', '*');
    responseHeaders.set('Content-Type', contentType || 'video/mp2t');

    if (response.headers.has('Content-Length')) {
      responseHeaders.set(
        'Content-Length',
        response.headers.get('Content-Length'),
      );
    }
    if (response.headers.has('Content-Range')) {
      responseHeaders.set(
        'Content-Range',
        response.headers.get('Content-Range'),
      );
    }
    if (response.headers.has('Accept-Ranges')) {
      responseHeaders.set(
        'Accept-Ranges',
        response.headers.get('Accept-Ranges'),
      );
    }

    return new Response(response.body, {
      status: response.status,
      headers: responseHeaders,
    });
  } catch (err) {
    return new Response(`Proxy Error: ${err.message}`, {
      status: 502,
      headers: { 'Access-Control-Allow-Origin': '*' },
    });
  }
}
