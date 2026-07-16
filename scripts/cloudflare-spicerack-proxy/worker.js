/**
 * ManaCalc Spicerack API proxy (Cloudflare Worker).
 *
 * Forwards requests to https://api.spicerack.gg when the VPS cannot open
 * TCP to Spicerack's AWS ELB (ConnectTimeout).
 *
 * On VPS .env:
 *   SPICERACK_BASE_URL=https://<this-worker>.workers.dev
 *   (no trailing slash)
 *
 * Optional Worker secret PROXY_TOKEN: if set, require header
 *   X-ManaCalc-Proxy-Token: <same value>
 */

const UPSTREAM = "https://api.spicerack.gg";

export default {
  async fetch(request, env) {
    return handleRequest(request, env);
  },
};

async function handleRequest(request, env) {
  const url = new URL(request.url);

  if (request.method === "OPTIONS") {
    return new Response(null, { headers: corsHeaders() });
  }

  if (url.pathname === "/" || url.pathname === "/health") {
    return new Response(
      JSON.stringify({
        status: "ok",
        service: "manacalc-spicerack-proxy",
        hint: "Set SPICERACK_BASE_URL=https://this-host",
      }),
      {
        headers: { "Content-Type": "application/json", ...corsHeaders() },
      }
    );
  }

  const required = (env.PROXY_TOKEN || "").trim();
  if (required) {
    const got = request.headers.get("X-ManaCalc-Proxy-Token") || "";
    if (got !== required) {
      return jsonError(403, "Missing or invalid X-ManaCalc-Proxy-Token");
    }
  }

  const upstreamUrl = `${UPSTREAM}${url.pathname}${url.search}`;

  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort("upstream-timeout"), 25000);
    let response;
    try {
      response = await fetch(upstreamUrl, {
        method: request.method,
        headers: filterHeaders(request.headers),
        body:
          request.method !== "GET" && request.method !== "HEAD"
            ? request.body
            : undefined,
        redirect: "follow",
        signal: controller.signal,
      });
    } finally {
      clearTimeout(timer);
    }

    const responseHeaders = new Headers(response.headers);
    for (const [k, v] of Object.entries(corsHeaders())) {
      responseHeaders.set(k, v);
    }

    return new Response(response.body, {
      status: response.status,
      statusText: response.statusText,
      headers: responseHeaders,
    });
  } catch (err) {
    return jsonError(
      502,
      "Failed to reach api.spicerack.gg from Cloudflare Worker",
      err && err.message ? err.message : String(err)
    );
  }
}

function jsonError(status, message, detail) {
  const body = { error: message };
  if (detail) body.detail = detail;
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...corsHeaders() },
  });
}

function corsHeaders() {
  return {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers":
      "Content-Type, Accept, User-Agent, X-API-Key, X-ManaCalc-Proxy-Token",
    "Access-Control-Max-Age": "86400",
  };
}

function filterHeaders(headers) {
  const out = new Headers();
  const allow = new Set([
    "content-type",
    "accept",
    "accept-language",
    "content-length",
    "user-agent",
    "x-api-key",
  ]);
  for (const [key, value] of headers) {
    if (allow.has(key.toLowerCase())) {
      out.append(key, value);
    }
  }
  if (!out.has("User-Agent")) {
    out.set("User-Agent", "ManaCalcSpicerackProxy/0.1");
  }
  return out;
}
