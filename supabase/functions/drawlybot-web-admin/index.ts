import "jsr:@supabase/functions-js/edge-runtime.d.ts";

import { verifyTelegramInitData } from "./_shared/telegram_auth.ts";
import { parseTelegramIds, permissionsForRole, resolveWebAdminRole } from "./_shared/roles.ts";

const maxAgeSeconds = 600;

async function readJsonLimited(req: Request, maxBytes: number): Promise<unknown> {
  const reader = req.body?.getReader();
  if (!reader) throw new Error("invalid_request_body");
  const chunks: Uint8Array[] = [];
  let total = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > maxBytes) {
        await reader.cancel();
        throw new Error("request_too_large");
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  const bytes = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  try {
    return JSON.parse(new TextDecoder().decode(bytes));
  } catch {
    throw new Error("invalid_request_body");
  }
}

async function getWebStatus(): Promise<unknown> {
  const supabaseUrl = Deno.env.get("SUPABASE_URL") || "";
  const secretKeysRaw = Deno.env.get("SUPABASE_SECRET_KEYS") || "";
  const legacyServiceRoleKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") || "";
  let secretKey = legacyServiceRoleKey;
  let useLegacyJwt = Boolean(legacyServiceRoleKey);
  if (secretKeysRaw) {
    try {
      const secretKeys: unknown = JSON.parse(secretKeysRaw);
      if (secretKeys && typeof secretKeys === "object" && !Array.isArray(secretKeys)) {
        const defaultKey = (secretKeys as Record<string, unknown>).default;
        if (typeof defaultKey === "string" && defaultKey.length > 0) {
          secretKey = defaultKey;
          useLegacyJwt = false;
        }
      }
    } catch {
      throw new Error("status_unavailable");
    }
  }
  if (!supabaseUrl || !secretKey) throw new Error("status_unavailable");
  const authHeaders: Record<string, string> = {
    "apikey": secretKey,
    "Content-Type": "application/json",
  };
  if (useLegacyJwt) authHeaders["Authorization"] = `Bearer ${secretKey}`;
  const response = await fetch(
    `${supabaseUrl.replace(/\/$/, "")}/rest/v1/rpc/drawlybot_web_status`,
    {
      method: "POST",
      headers: authHeaders,
      body: "{}",
    },
  );
  if (!response.ok) throw new Error("status_unavailable");
  const result: unknown = await response.json();
  if (!result || typeof result !== "object" || Array.isArray(result)) {
    throw new Error("status_unavailable");
  }
  return result;
}

async function recordWebAuditEvent(
  actorId: string,
  role: string,
  outcome: "success" | "unavailable",
): Promise<void> {
  const supabaseUrl = Deno.env.get("SUPABASE_URL") || "";
  const secretKeysRaw = Deno.env.get("SUPABASE_SECRET_KEYS") || "";
  const legacyServiceRoleKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") || "";
  let secretKey = legacyServiceRoleKey;
  let useLegacyJwt = Boolean(legacyServiceRoleKey);
  if (secretKeysRaw) {
    const secretKeys: unknown = JSON.parse(secretKeysRaw);
    if (secretKeys && typeof secretKeys === "object" && !Array.isArray(secretKeys)) {
      const defaultKey = (secretKeys as Record<string, unknown>).default;
      if (typeof defaultKey === "string" && defaultKey.length > 0) {
        secretKey = defaultKey;
        useLegacyJwt = false;
      }
    }
  }
  if (!supabaseUrl || !secretKey) throw new Error("audit_unavailable");
  const authHeaders: Record<string, string> = {
    "apikey": secretKey,
    "Content-Type": "application/json",
  };
  if (useLegacyJwt) authHeaders["Authorization"] = `Bearer ${secretKey}`;
  const response = await fetch(
    `${supabaseUrl.replace(/\/$/, "")}/rest/v1/rpc/drawlybot_web_audit_event`,
    {
      method: "POST",
      headers: authHeaders,
      body: JSON.stringify({
        p_actor_telegram_id: actorId,
        p_actor_role: role,
        p_action: "status_viewed",
        p_outcome: outcome,
      }),
    },
  );
  if (!response.ok) throw new Error("audit_unavailable");
}

async function getRecentAudit(actorId: string): Promise<unknown[]> {
  const supabaseUrl = Deno.env.get("SUPABASE_URL") || "";
  const secretKeysRaw = Deno.env.get("SUPABASE_SECRET_KEYS") || "";
  const legacyServiceRoleKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") || "";
  let secretKey = legacyServiceRoleKey;
  let useLegacyJwt = Boolean(legacyServiceRoleKey);
  if (secretKeysRaw) {
    const secretKeys: unknown = JSON.parse(secretKeysRaw);
    if (secretKeys && typeof secretKeys === "object" && !Array.isArray(secretKeys)) {
      const defaultKey = (secretKeys as Record<string, unknown>).default;
      if (typeof defaultKey === "string" && defaultKey.length > 0) {
        secretKey = defaultKey;
        useLegacyJwt = false;
      }
    }
  }
  if (!supabaseUrl || !secretKey) throw new Error("audit_unavailable");
  const authHeaders: Record<string, string> = {
    "apikey": secretKey,
    "Content-Type": "application/json",
  };
  if (useLegacyJwt) authHeaders["Authorization"] = `Bearer ${secretKey}`;
  const response = await fetch(
    `${supabaseUrl.replace(/\/$/, "")}/rest/v1/rpc/drawlybot_web_audit_recent`,
    {
      method: "POST",
      headers: authHeaders,
      body: JSON.stringify({
        p_limit: 50,
        p_actor_telegram_id: actorId,
        p_actor_role: "developer",
      }),
    },
  );
  if (!response.ok) throw new Error("audit_unavailable");
  const result: unknown = await response.json();
  if (!Array.isArray(result)) throw new Error("audit_unavailable");
  return result;
}

Deno.serve(async (req: Request) => {
  const origin = Deno.env.get("DRAWLYBOT_WEB_ORIGIN") || "";
  const requestOrigin = req.headers.get("Origin") || "";
  const corsOrigin = origin && requestOrigin === origin ? origin : "null";
  const headers = {
    "Access-Control-Allow-Origin": corsOrigin,
    "Access-Control-Allow-Headers": "content-type",
    "Access-Control-Allow-Methods": "POST, OPTIONS",
    "Access-Control-Max-Age": "600",
    "Vary": "Origin",
    "Content-Type": "application/json",
    "Cache-Control": "no-store",
  };
  if (req.method === "OPTIONS") return new Response("ok", { headers });
  if (req.method !== "POST") return Response.json({ error: "method_not_allowed" }, { status: 405, headers });
  if (!origin || requestOrigin !== origin) return Response.json({ error: "origin_not_allowed" }, { status: 403, headers });
  if (!(req.headers.get("Content-Type") || "").toLowerCase().startsWith("application/json")) {
    return Response.json({ error: "content_type_must_be_json" }, { status: 415, headers });
  }
  const contentLength = Number(req.headers.get("Content-Length") || 0);
  if (Number.isFinite(contentLength) && contentLength > 16384) {
    return Response.json({ error: "request_too_large" }, { status: 413, headers });
  }
  let body: Record<string, unknown>;
  try {
    const parsed = await readJsonLimited(req, 16384);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return Response.json({ error: "invalid_request_body" }, { status: 400, headers });
    }
    body = parsed as Record<string, unknown>;
  } catch (error) {
    const code = error instanceof Error ? error.message : "invalid_request_body";
    return Response.json(
      { error: code === "request_too_large" ? code : "invalid_request_body" },
      { status: code === "request_too_large" ? 413 : 400, headers },
    );
  }
  try {
    if ((body.action !== "session" && body.action !== "status" && body.action !== "audit") || typeof body.initData !== "string") {
      return Response.json({ error: "unsupported_action" }, { status: 400, headers });
    }
    const botToken = Deno.env.get("TELEGRAM_BOT_TOKEN") || "";
    if (!botToken) return Response.json({ error: "server_configuration_error" }, { status: 500, headers });
    const user = await verifyTelegramInitData(body.initData, botToken);
    const developerIds = parseTelegramIds(Deno.env.get("DRAWLYBOT_DEVELOPER_IDS"));
    const clientIds = parseTelegramIds(Deno.env.get("DRAWLYBOT_CLIENT_IDS"));
    const role = resolveWebAdminRole(user.id, developerIds, clientIds);
    if (role === "denied") return Response.json({ error: "not_authorized" }, { status: 403, headers });
    if (body.action === "audit") {
      if (role !== "developer") {
        return Response.json({ error: "not_authorized" }, { status: 403, headers });
      }
      try {
        const events = await getRecentAudit(user.id);
        return Response.json({ authenticated: true, role, events }, { headers });
      } catch {
        return Response.json({ error: "audit_unavailable" }, { status: 503, headers });
      }
    }
    if (body.action === "status") {
      try {
        const status = await getWebStatus();
        try {
          await recordWebAuditEvent(user.id, role, "success");
        } catch {
          // Audit logging must never expose internal errors or break read-only status.
        }
        return Response.json({
          authenticated: true,
          user: { id: user.id, username: user.username },
          role,
          status,
        }, { headers });
      } catch {
        try {
          await recordWebAuditEvent(user.id, role, "unavailable");
        } catch {
          // Best-effort audit logging only; never return internal details.
        }
        return Response.json({ error: "status_unavailable" }, { status: 503, headers });
      }
    }
    return Response.json({
      authenticated: true,
      user: { id: user.id, username: user.username },
      role,
      permissions: permissionsForRole(role),
      expires_in: maxAgeSeconds,
    }, { headers });
  } catch (error) {
    const message = error instanceof Error ? error.message : "unauthorized";
    const known = new Set(["invalid_init_data", "invalid_hash", "invalid_signature", "expired_init_data", "missing_user", "invalid_user", "invalid_user_id", "duplicate_parameter"]);
    return Response.json({ error: known.has(message) ? message : "unauthorized" }, { status: 401, headers });
  }
});
