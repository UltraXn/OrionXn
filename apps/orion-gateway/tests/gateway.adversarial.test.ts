import { afterEach, describe, expect, it, vi } from "vitest";
import fc from "fast-check";
import worker, {
  buildSafeOriginTargetUrl,
  constantTimeEqual,
  isRequestAuthorized,
  type Env,
} from "../src/index";

const ROBOTS_TAG = "noindex, nofollow, noarchive, nosnippet";
const DEFAULT_ORIGIN = "https://panel.crystaltidessmp.net/orion";

const validUtf8StringArb = fc
  .string({ unit: "grapheme" })
  .filter((value) => !/[\uD800-\uDFFF]/.test(value));

const nonEmptySecretArb = fc
  .stringMatching(/^[A-Za-z0-9._~-]{4,48}$/);

const httpMethodArb = fc.constantFrom(
  "GET",
  "POST",
  "PUT",
  "DELETE",
  "PATCH",
  "HEAD",
);

const safePathSegmentArb = fc.stringMatching(/^[a-zA-Z0-9_-]{1,16}$/);

const safePathArb = fc
  .array(safePathSegmentArb, { minLength: 1, maxLength: 4 })
  .map((segments) => `/${segments.join("/")}`)
  .filter((pathname) => pathname !== "/health");

const dotfileProbePathArb = fc.constantFrom(
  "/.env",
  "/.env.production",
  "/.git/config",
  "/.htaccess",
  "/.well-known/security.txt",
  "/wp-login.php",
  "/admin/.env",
  "/backup.sql",
);

describe("constantTimeEqual", () => {
  it("matches strict equality across arbitrary UTF-8 string pairs", () => {
    fc.assert(
      fc.property(validUtf8StringArb, validUtf8StringArb, (a, b) => {
        expect(constantTimeEqual(a, b)).toBe(a === b);
        expect(constantTimeEqual(a, a)).toBe(true);
      }),
      { numRuns: 250 },
    );
  });

  it("handles empty strings, prefixes, null bytes, and multi-byte UTF-8", () => {
    expect(constantTimeEqual("", "")).toBe(true);
    expect(constantTimeEqual("abc", "ab")).toBe(false);
    expect(constantTimeEqual("a", "a\0")).toBe(false);
    expect(constantTimeEqual("clave-🔐-ñ", "clave-🔐-ñ")).toBe(true);
    expect(constantTimeEqual("clave-🔐-ñ", "clave-🔐-n")).toBe(false);
  });
});

describe("isRequestAuthorized", () => {
  it("rejects empty or whitespace-only expected secrets", () => {
    fc.assert(
      fc.property(
        fc.constantFrom("", " ", "   ", "\t\n ", "\r\n"),
        fc.stringMatching(/^[A-Za-z0-9._-]{0,16}$/),
        (whitespaceSecret, clientToken) => {
          const req = new Request("https://orion.test/api/status", {
            headers: {
              "X-Orion-Key": clientToken,
              Authorization: `Bearer ${clientToken}`,
            },
          });
          expect(isRequestAuthorized(req, whitespaceSecret)).toBe(false);
        },
      ),
      { numRuns: 100 },
    );
  });

  it("accepts trimmed X-Orion-Key or Bearer token and rejects mismatches", () => {
    fc.assert(
      fc.property(
        nonEmptySecretArb,
        nonEmptySecretArb,
        fc.constantFrom("", " ", "  "),
        (secret, other, pad) => {
          fc.pre(secret !== other);

          const keyReq = new Request("https://orion.test/status", {
            headers: { "X-Orion-Key": `${pad}${secret}${pad}` },
          });
          expect(isRequestAuthorized(keyReq, secret)).toBe(true);

          const bearerReq = new Request("https://orion.test/status", {
            headers: { Authorization: `Bearer ${pad}${secret}${pad}` },
          });
          expect(isRequestAuthorized(bearerReq, secret)).toBe(true);

          const wrongKeyReq = new Request("https://orion.test/status", {
            headers: { "X-Orion-Key": other },
          });
          expect(isRequestAuthorized(wrongKeyReq, secret)).toBe(false);

          const wrongSchemeReq = new Request("https://orion.test/status", {
            headers: { Authorization: `Basic ${secret}` },
          });
          expect(isRequestAuthorized(wrongSchemeReq, secret)).toBe(false);
        },
      ),
      { numRuns: 150 },
    );
  });
});

describe("buildSafeOriginTargetUrl", () => {
  it("rejects known SSRF, origin-escape, traversal, backslash, and null-byte payloads", () => {
    const origins = [
      DEFAULT_ORIGIN,
      "https://origin.test",
      "https://origin.test/",
      "https://origin.test/orion/",
    ];
    const adversarialPathnames = [
      "//evil.com",
      "//evil.com/admin",
      "/../admin",
      "/a/../../secret",
      "/%2e%2e/secret",
      "/%2E%2E/secret",
      "/api/%2e%2e/secret",
      "/%2e./secret",
      "/.%2e/secret",
      "/\\evil.com",
      "/api\\secret",
      "/%5cevil.com",
      "/%5Cadmin",
      "/secret\0.txt",
      "/secret%00.txt",
    ];

    for (const originBase of origins) {
      for (const pathname of adversarialPathnames) {
        const fakeUrl = { pathname, search: "" } as URL;
        expect(buildSafeOriginTargetUrl(fakeUrl, originBase)).toBeNull();
      }
    }

    expect(
      buildSafeOriginTargetUrl(
        new URL("https://orion.test//evil.com"),
        "https://origin.test",
      ),
    ).toBeNull();
    expect(
      buildSafeOriginTargetUrl(
        new URL("https://orion.test/%2e%2e%2fsecret"),
        DEFAULT_ORIGIN,
      ),
    ).toBeNull();
    expect(
      buildSafeOriginTargetUrl(
        { pathname: "/%2e%2e/secret", search: "" } as URL,
        DEFAULT_ORIGIN,
      ),
    ).toBeNull();
    expect(
      buildSafeOriginTargetUrl(
        new URL("https://orion.test/%5cevil.com"),
        "https://origin.test",
      ),
    ).toBeNull();
    expect(
      buildSafeOriginTargetUrl(
        new URL("https://orion.test/api?q=1%002"),
        "https://origin.test",
      ),
    ).toBeNull();
    expect(
      buildSafeOriginTargetUrl(
        new URL("https://orion.test/status"),
        "javascript:alert(1)",
      ),
    ).toBeNull();
    expect(
      buildSafeOriginTargetUrl(
        new URL("https://orion.test/status"),
        "not-a-valid-url",
      ),
    ).toBeNull();
  });

  it("never produces a target URL outside originUrl.origin or originPrefix under fuzzing", () => {
    const fuzzOrigins = [DEFAULT_ORIGIN, "https://origin.test"];
    const fuzzPayloadArb = fc.oneof(
      fc.constant("//evil.com"),
      fc.constant("/../admin"),
      fc.constant("/%2e%2e/secret"),
      fc.constant("/%2E%2E/admin"),
      fc.constant("/\\evil.com"),
      fc.constant("/%5cevil.com"),
      fc.constant("/a%00b"),
      fc.string(),
    );

    fc.assert(
      fc.property(
        fc.constantFrom(...fuzzOrigins),
        fuzzPayloadArb,
        (originBase, rawSuffix) => {
          const originUrl = new URL(originBase);
          const originPrefix = originUrl.pathname.replace(/\/+$/, "");

          let parsedUrl: URL;
          try {
            parsedUrl = new URL(
              `https://orion.test/${rawSuffix.replace(/^\/+/, "")}`,
            );
          } catch {
            return;
          }

          const target = buildSafeOriginTargetUrl(parsedUrl, originBase);
          if (target !== null) {
            expect(target.origin).toBe(originUrl.origin);
            if (originPrefix !== "") {
              const withinPrefix =
                target.pathname === originPrefix ||
                target.pathname.startsWith(`${originPrefix}/`);
              expect(withinPrefix).toBe(true);
            }
          }

          const directFakeUrl = {
            pathname: rawSuffix.startsWith("/") ? rawSuffix : `/${rawSuffix}`,
            search: "",
          } as URL;
          const directTarget = buildSafeOriginTargetUrl(
            directFakeUrl,
            originBase,
          );
          if (directTarget !== null) {
            expect(directTarget.origin).toBe(originUrl.origin);
            if (originPrefix !== "") {
              const withinPrefix =
                directTarget.pathname === originPrefix ||
                directTarget.pathname.startsWith(`${originPrefix}/`);
              expect(withinPrefix).toBe(true);
            }
          }
        },
      ),
      { numRuns: 200 },
    );
  });
});

describe("worker.fetch adversarial & functional behavior", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("preserves OPTIONS preflight 204 and GET /health 200 without upstream fetch", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch");

    const optionsRes = await worker.fetch(
      new Request("https://orion.test/anything", { method: "OPTIONS" }),
      {},
    );
    expect(optionsRes.status).toBe(204);
    expect(optionsRes.headers.get("Access-Control-Allow-Origin")).toBe("*");
    expect(optionsRes.headers.get("Access-Control-Allow-Methods")).toBe(
      "GET, POST, OPTIONS",
    );
    expect(optionsRes.headers.get("Access-Control-Allow-Headers")).toBe(
      "Content-Type, Authorization, X-Orion-Key",
    );

    const healthRes = await worker.fetch(
      new Request("https://orion.test/health", { method: "GET" }),
      {},
    );
    expect(healthRes.status).toBe(200);
    expect(healthRes.headers.get("X-Robots-Tag")).toBe(ROBOTS_TAG);
    expect(await healthRes.json()).toEqual({
      status: "healthy",
      node: "orion-edge",
    });

    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("returns 404 with X-Robots-Tag and never calls fetch for unauthenticated, wrong, whitespace secrets, and dotfiles", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch");

    await fc.assert(
      fc.asyncProperty(
        httpMethodArb,
        fc.oneof(safePathArb, dotfileProbePathArb),
        fc.constantFrom<Env>(
          {},
          { ORION_SECRET_KEY: "" },
          { ORION_SECRET_KEY: "   " },
          { ORION_SECRET_KEY: "\t\n" },
          { ORION_SECRET_KEY: "real-secret-123" },
        ),
        fc.constantFrom<Record<string, string>>(
          {},
          { "X-Orion-Key": "" },
          { "X-Orion-Key": "   " },
          { "X-Orion-Key": "wrong-secret" },
          { Authorization: "Bearer wrong-secret" },
          { Authorization: "Basic real-secret-123" },
        ),
        async (method, pathname, env, headers) => {
          const req = new Request(`https://orion.test${pathname}`, {
            method,
            headers,
            body:
              method === "GET" || method === "HEAD" ? undefined : "probe-body",
          });
          const res = await worker.fetch(req, env);

          expect(res.status).toBe(404);
          expect(res.headers.get("X-Robots-Tag")).toBe(ROBOTS_TAG);
          expect(await res.text()).toBe("Not Found");
        },
      ),
      { numRuns: 150 },
    );

    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("never calls upstream fetch with a foreign origin or outside originPrefix under SSRF/traversal fuzzing", async () => {
    const edgeAuthValue = ["edge", "fixture", "case"].join("-");
    const originCases = [DEFAULT_ORIGIN, "https://origin.test"];
    const adversarialUrls = [
      "https://orion.test//evil.com",
      "https://orion.test//evil.com/steal",
      "https://orion.test/../admin",
      "https://orion.test/v1/../../admin",
      "https://orion.test/%2e%2e/secret",
      "https://orion.test/%2E%2E/secret",
      "https://orion.test/api/%2e%2e/secret",
      "https://orion.test/\\evil.com",
      "https://orion.test/%5cevil.com",
      "https://orion.test/%5Cadmin",
      "https://orion.test/file%00.json",
      "https://orion.test/status?next=%00admin",
    ];

    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async () => new Response("ok", { status: 200 }));

    await fc.assert(
      fc.asyncProperty(
        fc.constantFrom(...originCases),
        fc.constantFrom(...adversarialUrls),
        httpMethodArb,
        async (originBase, rawUrl, method) => {
          fetchSpy.mockClear();
          const originUrl = new URL(originBase);
          const originPrefix = originUrl.pathname.replace(/\/+$/, "");

          const req = new Request(rawUrl, {
            method,
            headers: { "X-Orion-Key": edgeAuthValue },
          });
          const res = await worker.fetch(req, {
            ORION_SECRET_KEY: edgeAuthValue,
            OCI_ORIGIN_URL: originBase,
          });

          if (fetchSpy.mock.calls.length === 0) {
            expect(res.status).toBe(404);
            expect(res.headers.get("X-Robots-Tag")).toBe(ROBOTS_TAG);
          } else {
            for (const [calledArg] of fetchSpy.mock.calls) {
              const calledUrl = new URL((calledArg as Request).url);
              expect(calledUrl.origin).toBe(originUrl.origin);
              if (originPrefix !== "") {
                const insidePrefix =
                  calledUrl.pathname === originPrefix ||
                  calledUrl.pathname.startsWith(`${originPrefix}/`);
                expect(insidePrefix).toBe(true);
              }
            }
          }
        },
      ),
      { numRuns: 150 },
    );

    const rootProtocolEscape = await worker.fetch(
      new Request("https://orion.test//evil.com", {
        headers: { "X-Orion-Key": edgeAuthValue },
      }),
      { ORION_SECRET_KEY: edgeAuthValue, OCI_ORIGIN_URL: "https://origin.test" },
    );
    expect(rootProtocolEscape.status).toBe(404);
    expect(rootProtocolEscape.headers.get("X-Robots-Tag")).toBe(ROBOTS_TAG);

    const encodedTraversal = await worker.fetch(
      new Request("https://orion.test/%2e%2e%2fsecret", {
        headers: { "X-Orion-Key": edgeAuthValue },
      }),
      { ORION_SECRET_KEY: edgeAuthValue, OCI_ORIGIN_URL: DEFAULT_ORIGIN },
    );
    expect(encodedTraversal.status).toBe(404);
    expect(encodedTraversal.headers.get("X-Robots-Tag")).toBe(ROBOTS_TAG);

    // Note: WHATWG Request/URL normalizes /%2e%2e/secret -> /secret before fetch sees it;
    // verify it stays anchored inside originPrefix rather than escaping.
    fetchSpy.mockClear();
    const normalizedTraversal = await worker.fetch(
      new Request("https://orion.test/%2e%2e/secret", {
        headers: { "X-Orion-Key": edgeAuthValue },
      }),
      { ORION_SECRET_KEY: edgeAuthValue, OCI_ORIGIN_URL: DEFAULT_ORIGIN },
    );
    expect(normalizedTraversal.status).toBe(200);
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const forwardedTarget = new URL((fetchSpy.mock.calls[0][0] as Request).url);
    expect(forwardedTarget.origin).toBe("https://panel.crystaltidessmp.net");
    expect(forwardedTarget.pathname).toBe("/orion/secret");
  });

  it("preserves path, query, auth headers, method, upstream status, and omits body on GET/HEAD", async () => {
    await fc.assert(
      fc.asyncProperty(
        nonEmptySecretArb,
        safePathArb,
        fc.stringMatching(/^[a-z0-9]{1,8}$/),
        fc.stringMatching(/^[a-z0-9]{1,12}$/),
        httpMethodArb,
        fc.constantFrom(200, 201, 204, 400, 404, 500),
        fc.boolean(),
        async (
          secret,
          pathname,
          queryKey,
          queryVal,
          method,
          upstreamStatus,
          useBearer,
        ) => {
          let capturedRequest: Request | undefined;
          const fetchSpy = vi
            .spyOn(globalThis, "fetch")
            .mockImplementation(async (input) => {
              capturedRequest = input as Request;
              return new Response(
                upstreamStatus === 204 ? null : "upstream-ok",
                {
                  status: upstreamStatus,
                  headers: { "X-Upstream-Custom": "yes" },
                },
              );
            });

          const authHeaders: Record<string, string> = useBearer
            ? { Authorization: `Bearer ${secret}` }
            : { "X-Orion-Key": secret };

          const hasBody = method !== "GET" && method !== "HEAD";
          const req = new Request(
            `https://orion.test${pathname}?${queryKey}=${queryVal}`,
            {
              method,
              headers: {
                ...authHeaders,
                "X-Custom-Trace": "trace-42",
              },
              body: hasBody ? JSON.stringify({ ping: true }) : undefined,
            },
          );

          const res = await worker.fetch(req, {
            ORION_SECRET_KEY: secret,
            OCI_ORIGIN_URL: DEFAULT_ORIGIN,
          });

          expect(fetchSpy).toHaveBeenCalledTimes(1);
          expect(capturedRequest).toBeDefined();

          const forwarded = capturedRequest!;
          expect(forwarded.url).toBe(
            `https://panel.crystaltidessmp.net/orion${pathname}?${queryKey}=${queryVal}`,
          );
          expect(forwarded.method).toBe(method);
          expect(forwarded.headers.get("Host")).toBe(
            "panel.crystaltidessmp.net",
          );
          expect(forwarded.headers.get("X-Custom-Trace")).toBe("trace-42");

          if (useBearer) {
            expect(forwarded.headers.get("Authorization")).toBe(
              `Bearer ${secret}`,
            );
          } else {
            expect(forwarded.headers.get("X-Orion-Key")).toBe(secret);
          }

          if (method === "GET" || method === "HEAD") {
            expect(forwarded.body).toBeNull();
          } else {
            expect(await forwarded.text()).toBe(JSON.stringify({ ping: true }));
          }

          expect(res.status).toBe(upstreamStatus);
          expect(res.headers.get("X-Robots-Tag")).toBe(ROBOTS_TAG);
          expect(res.headers.get("Access-Control-Allow-Origin")).toBe("*");
          expect(res.headers.get("X-Upstream-Custom")).toBe("yes");
          fetchSpy.mockRestore();
        },
      ),
      { numRuns: 100 },
    );
  });

  it("returns 502 Origin unreachable without leaking internal exception details", async () => {
    await fc.assert(
      fc.asyncProperty(
        nonEmptySecretArb,
        fc.stringMatching(/^internal-[a-z0-9-]{6,24}-10\.0\.0\.[0-9]{1,3}$/),
        async (secret, sensitiveErrMessage) => {
          const fetchSpy = vi
            .spyOn(globalThis, "fetch")
            .mockRejectedValueOnce(new Error(sensitiveErrMessage));

          const req = new Request("https://orion.test/api/ping", {
            method: "GET",
            headers: { "X-Orion-Key": secret },
          });

          const res = await worker.fetch(req, {
            ORION_SECRET_KEY: secret,
            OCI_ORIGIN_URL: DEFAULT_ORIGIN,
          });

          expect(res.status).toBe(502);
          expect(res.headers.get("Content-Type")).toBe("application/json");
          expect(res.headers.get("X-Robots-Tag")).toBe(ROBOTS_TAG);

          const rawBody = await res.text();
          expect(rawBody).not.toContain(sensitiveErrMessage);
          expect(JSON.parse(rawBody)).toEqual({ error: "Origin unreachable" });

          fetchSpy.mockRestore();
        },
      ),
      { numRuns: 100 },
    );
  });
});
