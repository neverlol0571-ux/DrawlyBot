import "jsr:@supabase/functions-js/edge-runtime.d.ts";

const corsHeaders = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, apikey, content-type",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};

async function sha256(value: string): Promise<string> {
  const bytes = new TextEncoder().encode(value);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

Deno.serve(async (req: Request) => {
  if (req.method === "OPTIONS") {
    return new Response("ok", { headers: corsHeaders });
  }
  if (req.method !== "POST") {
    return new Response(JSON.stringify({ error: "method_not_allowed" }), {
      status: 405,
      headers: { ...corsHeaders, "Content-Type": "application/json" },
    });
  }

  const supplied = (req.headers.get("Authorization") || "").replace(/^Bearer\s+/i, "").trim();
  if (supplied.length < 32 || supplied.length > 256) {
    return new Response(JSON.stringify({ error: "unauthorized" }), {
      status: 401,
      headers: { ...corsHeaders, "Content-Type": "application/json" },
    });
  }

  const supabaseUrl = Deno.env.get("SUPABASE_URL");
  const serviceKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
  if (!supabaseUrl || !serviceKey) {
    return new Response(JSON.stringify({ error: "server_configuration_error" }), {
      status: 500,
      headers: { ...corsHeaders, "Content-Type": "application/json" },
    });
  }

  let body: { action?: string; payload?: Record<string, unknown> };
  try {
    body = await req.json();
  } catch {
    return new Response(JSON.stringify({ error: "invalid_json" }), {
      status: 400,
      headers: { ...corsHeaders, "Content-Type": "application/json" },
    });
  }

  const action = String(body.action || "");
  const allowed = new Set(["status", "heartbeat", "request", "claim", "poll", "complete", "release", "sync_snapshot", "get_snapshot"]);
  if (!allowed.has(action)) {
    return new Response(JSON.stringify({ error: "unsupported_action" }), {
      status: 400,
      headers: { ...corsHeaders, "Content-Type": "application/json" },
    });
  }

  const snapshotAction = action === "sync_snapshot" || action === "get_snapshot";
  const rpcName = snapshotAction ? "drawlybot_sync_snapshot" : "drawlybot_control";
  const rpcArgs = snapshotAction
    ? {
        p_action: action === "sync_snapshot" ? "sync" : "get",
        p_device_id: String(body.payload?.device_id || ""),
        p_payload: body.payload || {},
        p_token_hash: await sha256(supplied),
      }
    : {
        p_action: action,
        p_payload: body.payload || {},
        p_token_hash: await sha256(supplied),
      };
  const rpc = await fetch(`${supabaseUrl}/rest/v1/rpc/${rpcName}`, {
    method: "POST",
    headers: {
      "apikey": serviceKey,
      "Authorization": `Bearer ${serviceKey}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(rpcArgs),
  });

  const result = await rpc.text();
  return new Response(result, {
    status: rpc.ok ? 200 : (rpc.status === 401 || rpc.status === 403 ? 401 : 400),
    headers: { ...corsHeaders, "Content-Type": "application/json" },
  });
});
