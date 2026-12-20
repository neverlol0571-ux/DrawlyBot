const encoder = new TextEncoder();
const maxAgeSeconds = 600;

function hex(bytes: ArrayBuffer): string {
  return Array.from(new Uint8Array(bytes), (b) => b.toString(16).padStart(2, "0")).join("");
}

function safeEqual(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

async function hmac(keyBytes: Uint8Array, value: string): Promise<ArrayBuffer> {
  const keyBuffer = new Uint8Array(keyBytes).buffer as ArrayBuffer;
  const key = await crypto.subtle.importKey("raw", keyBuffer, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return crypto.subtle.sign("HMAC", key, encoder.encode(value));
}

export async function verifyTelegramInitData(
  initData: string,
  botToken: string,
  nowSeconds = Math.floor(Date.now() / 1000),
): Promise<Record<string, string>> {
  if (!initData || initData.length > 8192) throw new Error("invalid_init_data");
  const params = new URLSearchParams(initData);
  const seen = new Set<string>();
  for (const [key] of params.entries()) {
    if (seen.has(key)) throw new Error("duplicate_parameter");
    seen.add(key);
  }
  const suppliedHash = params.get("hash") || "";
  if (!/^[a-f0-9]{64}$/i.test(suppliedHash)) throw new Error("invalid_hash");
  params.delete("hash");
  // URLSearchParams keys are ASCII protocol names; use locale-independent ordering.
  const pairs = Array.from(params.entries()).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0);
  const checkString = pairs.map(([key, value]) => key + "=" + value).join("\n");
  const secret = await hmac(encoder.encode("WebAppData"), botToken);
  const expected = hex(await hmac(new Uint8Array(secret), checkString));
  if (!safeEqual(expected, suppliedHash.toLowerCase())) throw new Error("invalid_signature");
  const authDate = Number(params.get("auth_date") || 0);
  if (!Number.isSafeInteger(authDate) || authDate <= 0 || authDate > nowSeconds + 30 || nowSeconds - authDate > maxAgeSeconds) {
    throw new Error("expired_init_data");
  }
  const rawUser = params.get("user");
  if (!rawUser) throw new Error("missing_user");
  let parsedUser: unknown;
  try { parsedUser = JSON.parse(rawUser); } catch { throw new Error("invalid_user"); }
  if (!parsedUser || typeof parsedUser !== "object" || Array.isArray(parsedUser)) throw new Error("invalid_user");
  const user = parsedUser as Record<string, unknown>;
  const id = Number(user.id);
  if (!Number.isSafeInteger(id) || id <= 0) throw new Error("invalid_user_id");
  return { id: String(id), username: typeof user.username === "string" ? user.username : "" };
}
