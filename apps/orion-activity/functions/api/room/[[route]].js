// Cloudflare Pages Functions - Distributed KV Room State Synchronization for Discord Activities
const MEMORY_FALLBACK = new Map();
const ROOM_TTL_SECONDS = 21600; // 6 horas (renovables con cada acción/reproducción)
const CHANNEL_ID_REGEX = /^[a-zA-Z0-9_-]{1,64}$/;
const FORBIDDEN_KEYS = new Set(['__proto__', 'constructor', 'prototype']);

export function sanitizeChannelId(raw) {
  if (typeof raw !== 'string') return 'global';
  if (!CHANNEL_ID_REGEX.test(raw)) return 'global';
  if (FORBIDDEN_KEYS.has(raw.toLowerCase())) return 'global';
  return raw;
}

function isPlainObject(value) {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) {
    return false;
  }
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

function validateSafeMediaUrl(raw, fieldName) {
  if (typeof raw !== 'string') {
    return { ok: false, error: `${fieldName} must be a string` };
  }
  if (/[\u0000-\u001f\u007f]/.test(raw)) {
    return { ok: false, error: `${fieldName} contains control characters` };
  }
  const trimmed = raw.trim();
  if (trimmed.length > 2048) {
    return { ok: false, error: `${fieldName} exceeds max length` };
  }
  if (trimmed === '') {
    return { ok: true, value: '' };
  }
  if (trimmed.startsWith('/')) {
    if (trimmed.startsWith('//') || trimmed.startsWith('/\\')) {
      return { ok: false, error: `${fieldName} has unsafe relative URL` };
    }
    return { ok: true, value: trimmed };
  }
  let parsed;
  try {
    parsed = new URL(trimmed);
  } catch {
    return { ok: false, error: `${fieldName} is not a valid URL` };
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    return { ok: false, error: `${fieldName} uses disallowed URL scheme` };
  }
  return { ok: true, value: trimmed };
}

export function sanitizeRoomPatch(body) {
  if (!isPlainObject(body)) {
    return {
      ok: false,
      status: 400,
      error: 'Invalid room payload: expected a plain JSON object',
    };
  }

  const patch = {};

  if (Object.hasOwn(body, 'title')) {
    const val = body.title;
    if (typeof val !== 'string' || /[\u0000-\u001f\u007f]/.test(val)) {
      return { ok: false, status: 400, error: 'title must be a valid string' };
    }
    if (val.length > 500) {
      return { ok: false, status: 400, error: 'title exceeds max length' };
    }
    patch.title = val.trim();
  }

  if (Object.hasOwn(body, 'streamUrl')) {
    const res = validateSafeMediaUrl(body.streamUrl, 'streamUrl');
    if (!res.ok) return { ok: false, status: 400, error: res.error };
    patch.streamUrl = res.value;
  }

  if (Object.hasOwn(body, 'cover')) {
    const res = validateSafeMediaUrl(body.cover, 'cover');
    if (!res.ok) return { ok: false, status: 400, error: res.error };
    patch.cover = res.value;
  }

  if (Object.hasOwn(body, 'episode')) {
    const val = body.episode;
    if (
      typeof val !== 'number' ||
      !Number.isInteger(val) ||
      val < 1 ||
      val > 9999
    ) {
      return {
        ok: false,
        status: 400,
        error: 'episode must be an integer between 1 and 9999',
      };
    }
    patch.episode = val;
  }

  if (Object.hasOwn(body, 'source')) {
    const val = body.source;
    if (typeof val !== 'string' || /[\u0000-\u001f\u007f]/.test(val)) {
      return {
        ok: false,
        status: 400,
        error: 'source must be a valid string',
      };
    }
    if (val.length > 120) {
      return { ok: false, status: 400, error: 'source exceeds max length' };
    }
    patch.source = val.trim();
  }

  if (Object.hasOwn(body, 'isPlaying')) {
    if (typeof body.isPlaying !== 'boolean') {
      return {
        ok: false,
        status: 400,
        error: 'isPlaying must be a boolean',
      };
    }
    patch.isPlaying = body.isPlaying;
  }

  if (Object.hasOwn(body, 'currentTime')) {
    const val = body.currentTime;
    if (
      typeof val !== 'number' ||
      !Number.isFinite(val) ||
      val < 0 ||
      val > 86400
    ) {
      return {
        ok: false,
        status: 400,
        error: 'currentTime must be a finite number between 0 and 86400',
      };
    }
    patch.currentTime = val;
  }

  return { ok: true, patch };
}

export async function onRequestGet(context) {
  const url = new URL(context.request.url);
  const pathParts = url.pathname.split('/').filter(Boolean);
  const channelId = sanitizeChannelId(
    pathParts[2] || url.searchParams.get('channel_id'),
  );

  let room = null;

  // 1. Try fetching from Cloudflare KV (Global synchronized storage across all edge nodes)
  if (context.env && context.env.ORION_ROOMS) {
    try {
      const kvData = await context.env.ORION_ROOMS.get(`room:${channelId}`);
      if (kvData) {
        room = JSON.parse(kvData);
      }
    } catch (e) {
      console.warn('KV read error:', e);
    }
  }

  // 2. Fallback to memory
  if (!room) {
    room = MEMORY_FALLBACK.get(channelId);
  }

  // 3. Default empty state
  if (!room) {
    room = {
      channelId,
      title: '',
      streamUrl: '',
      episode: 1,
      isPlaying: false,
      currentTime: 0,
      updatedAt: Date.now(),
    };
  }

  return new Response(JSON.stringify(room), {
    headers: {
      'Content-Type': 'application/json',
      'Access-Control-Allow-Origin': '*',
      'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
      'Access-Control-Allow-Headers': 'Content-Type',
      'Cache-Control': 'no-cache, no-store, must-revalidate',
    },
  });
}

export async function onRequestPost(context) {
  const url = new URL(context.request.url);
  const pathParts = url.pathname.split('/').filter(Boolean);
  const channelId = sanitizeChannelId(
    pathParts[2] || url.searchParams.get('channel_id'),
  );

  try {
    const body = await context.request.json();
    const sanitized = sanitizeRoomPatch(body);
    if (!sanitized.ok) {
      return new Response(JSON.stringify({ error: sanitized.error }), {
        status: sanitized.status,
        headers: {
          'Content-Type': 'application/json',
          'Access-Control-Allow-Origin': '*',
        },
      });
    }

    let current = {};

    if (context.env && context.env.ORION_ROOMS) {
      try {
        const kvData = await context.env.ORION_ROOMS.get(`room:${channelId}`);
        if (kvData) {
          const parsedKv = JSON.parse(kvData);
          if (isPlainObject(parsedKv)) {
            current = parsedKv;
          }
        }
      } catch {
        // Ignore KV parse error and fall back to memory cache
      }
    }

    if (Object.keys(current).length === 0) {
      current = MEMORY_FALLBACK.get(channelId) || {};
    }

    const updated = {
      ...current,
      ...sanitized.patch,
      channelId,
      updatedAt: Date.now(),
    };

    // Save to Cloudflare KV with 6 hours TTL (21600s) unless explicitly cleared
    const isCleared =
      sanitized.patch.streamUrl === '' &&
      (!sanitized.patch.title || sanitized.patch.title === '');

    if (context.env && context.env.ORION_ROOMS) {
      try {
        if (isCleared) {
          await context.env.ORION_ROOMS.delete(`room:${channelId}`);
        } else {
          await context.env.ORION_ROOMS.put(
            `room:${channelId}`,
            JSON.stringify(updated),
            {
              expirationTtl: ROOM_TTL_SECONDS,
            },
          );
        }
      } catch (e) {
        console.warn('KV write/delete error:', e);
      }
    }

    // Always update local memory cache too
    if (isCleared) {
      MEMORY_FALLBACK.delete(channelId);
    } else {
      MEMORY_FALLBACK.set(channelId, updated);
    }

    return new Response(JSON.stringify({ success: true, room: updated }), {
      headers: {
        'Content-Type': 'application/json',
        'Access-Control-Allow-Origin': '*',
        'Cache-Control': 'no-cache, no-store, must-revalidate',
      },
    });
  } catch (err) {
    return new Response(JSON.stringify({ error: err.message }), {
      status: 400,
      headers: {
        'Content-Type': 'application/json',
        'Access-Control-Allow-Origin': '*',
      },
    });
  }
}

export async function onRequestOptions() {
  return new Response(null, {
    headers: {
      'Access-Control-Allow-Origin': '*',
      'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
      'Access-Control-Allow-Headers': 'Content-Type',
    },
  });
}
