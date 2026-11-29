/**
 * orion.ultraxn.workers.dev — Edge Gateway y Escudo Zero-Trust para Orion
 * =====================================================================
 * Fachada pública invisible. Si no viene el header X-Orion-Key o Bearer válido,
 * responde 404 instantáneamente sin tocar la infraestructura de OCI ni gastar recursos.
 */

export interface Env {
  ENVIRONMENT?: string;
  OCI_ORIGIN_URL?: string;
  ORION_SECRET_KEY?: string;
}

const DEFAULT_ORIGIN = "https://panel.crystaltidessmp.net/orion";
const DEFAULT_SECRET = "";
const ROBOTS_TAG = "noindex, nofollow, noarchive, nosnippet";

const utf8Encoder = new TextEncoder();

function notFoundResponse(): Response {
  return new Response("Not Found", {
    status: 404,
    headers: {
      "Content-Type": "text/plain",
      "X-Robots-Tag": ROBOTS_TAG,
    },
  });
}

/**
 * Compares two strings in constant time over their UTF-8 byte representation
 * without early exit leakage.
 */
export function constantTimeEqual(a: string, b: string): boolean {
  const aBytes = utf8Encoder.encode(a);
  const bBytes = utf8Encoder.encode(b);
  const maxLength = Math.max(aBytes.length, bBytes.length);
  let diff = aBytes.length ^ bBytes.length;

  for (let i = 0; i < maxLength; i += 1) {
    const byteA = i < aBytes.length ? aBytes[i] : 0;
    const byteB = i < bBytes.length ? bBytes[i] : 0;
    diff |= byteA ^ byteB;
  }

  return diff === 0;
}

/**
 * Validates that expectedSecret is non-empty after trimming and matches either
 * trimmed X-Orion-Key or trimmed Authorization Bearer token in constant time.
 */
export function isRequestAuthorized(
  request: Request,
  expectedSecret: string,
): boolean {
  const trimmedExpected = expectedSecret.trim();
  if (trimmedExpected.length === 0) {
    return false;
  }

  const clientKey = (request.headers.get("X-Orion-Key") ?? "").trim();
  const authHeader = (request.headers.get("Authorization") ?? "").trim();
  const bearerToken = authHeader.startsWith("Bearer ")
    ? authHeader.slice(7).trim()
    : "";

  const keyMatches = constantTimeEqual(clientKey, trimmedExpected);
  const bearerMatches = constantTimeEqual(bearerToken, trimmedExpected);
  return keyMatches || bearerMatches;
}

/**
 * Builds a validated upstream URL anchored to originBase, rejecting traversal,
 * backslashes, null bytes, encoded traversal, and protocol-relative escapes.
 */
export function buildSafeOriginTargetUrl(
  requestUrl: URL,
  originBase: string,
): URL | null {
  let originUrl: URL;
  try {
    originUrl = new URL(originBase);
  } catch {
    return null;
  }

  if (originUrl.protocol !== "http:" && originUrl.protocol !== "https:") {
    return null;
  }

  const rawPath = requestUrl.pathname;
  const rawSearch = requestUrl.search;

  if (
    rawPath.includes("\\") ||
    rawPath.includes("\0") ||
    rawSearch.includes("\0") ||
    /%00/i.test(rawPath) ||
    /%00/i.test(rawSearch) ||
    /%5c/i.test(rawPath) ||
    /%2e%2e/i.test(rawPath) ||
    rawPath.startsWith("//")
  ) {
    return null;
  }

  const segments = rawPath.split("/");
  for (const segment of segments) {
    const lower = segment.toLowerCase();
    if (
      segment === ".." ||
      lower === "%2e." ||
      lower === ".%2e" ||
      lower === "%2e%2e"
    ) {
      return null;
    }
  }

  const originPrefix = originUrl.pathname.replace(/\/+$/, "");
  const normalizedPath = rawPath.startsWith("/") ? rawPath : `/${rawPath}`;
  const combinedPath = `${originPrefix}${normalizedPath}`;

  let targetUrl: URL;
  try {
    targetUrl = new URL(`${combinedPath}${rawSearch}`, originUrl.origin);
  } catch {
    return null;
  }

  if (targetUrl.origin !== originUrl.origin) {
    return null;
  }

  if (
    originPrefix !== "" &&
    targetUrl.pathname !== originPrefix &&
    !targetUrl.pathname.startsWith(`${originPrefix}/`)
  ) {
    return null;
  }

  return targetUrl;
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);

    // 1. Manejo de CORS (Preflight)
    if (request.method === "OPTIONS") {
      return new Response(null, {
        status: 204,
        headers: {
          "Access-Control-Allow-Origin": "*",
          "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
          "Access-Control-Allow-Headers":
            "Content-Type, Authorization, X-Orion-Key",
        },
      });
    }

    // 2. Healthcheck neutro
    if (url.pathname === "/health" && request.method === "GET") {
      return new Response(
        JSON.stringify({ status: "healthy", node: "orion-edge" }),
        {
          status: 200,
          headers: {
            "Content-Type": "application/json",
            "X-Robots-Tag": ROBOTS_TAG,
          },
        },
      );
    }

    // 3. Verificación de Seguridad en el Edge (Cero Acceso a Extraños)
    const expectedSecret = env.ORION_SECRET_KEY || DEFAULT_SECRET;
    if (!isRequestAuthorized(request, expectedSecret)) {
      // 404 silencioso: Si alguien intenta escanear, el endpoint parece no existir
      return notFoundResponse();
    }

    // 4. Proxy hacia OCI
    const originBase = env.OCI_ORIGIN_URL || DEFAULT_ORIGIN;
    const targetUrl = buildSafeOriginTargetUrl(url, originBase);
    if (targetUrl === null) {
      return notFoundResponse();
    }

    const forwardHeaders = new Headers(request.headers);
    forwardHeaders.set("Host", targetUrl.host);

    const omitBody = request.method === "GET" || request.method === "HEAD";
    const forwardInit: RequestInit & { duplex?: "half" } = {
      method: request.method,
      headers: forwardHeaders,
      redirect: "follow",
    };

    if (!omitBody && request.body !== null) {
      forwardInit.body = request.body;
      forwardInit.duplex = "half";
    }

    // Reenviar request preservando headers y body
    const forwardRequest = new Request(targetUrl.toString(), forwardInit);

    try {
      const response = await fetch(forwardRequest);
      const newHeaders = new Headers(response.headers);
      newHeaders.set("X-Robots-Tag", ROBOTS_TAG);
      newHeaders.set("Access-Control-Allow-Origin", "*");

      return new Response(response.body, {
        status: response.status,
        headers: newHeaders,
      });
    } catch (_err: unknown) {
      void _err;
      return new Response(JSON.stringify({ error: "Origin unreachable" }), {
        status: 502,
        headers: {
          "Content-Type": "application/json",
          "X-Robots-Tag": ROBOTS_TAG,
        },
      });
    }
  },
};
