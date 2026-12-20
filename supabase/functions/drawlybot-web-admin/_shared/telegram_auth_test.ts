import { assertEquals, assertRejects } from "jsr:@std/assert";
import { verifyTelegramInitData } from "./telegram_auth.ts";

const token = "123456:TEST_TOKEN_FOR_UNIT_TESTS_ONLY";
const now = 1_800_000_000;

async function hmac(keyBytes: Uint8Array, value: string): Promise<ArrayBuffer> {
  const keyBuffer = new Uint8Array(keyBytes).buffer as ArrayBuffer;
  const key = await crypto.subtle.importKey("raw", keyBuffer, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return crypto.subtle.sign("HMAC", key, new TextEncoder().encode(value));
}

function hex(bytes: ArrayBuffer): string {
  return Array.from(new Uint8Array(bytes), (b) => b.toString(16).padStart(2, "0")).join("");
}

async function signedData(fields: Record<string, string>): Promise<string> {
  const params = new URLSearchParams(fields);
  const pairs = Array.from(params.entries()).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0);
  const check = pairs.map(([k, v]) => k + "=" + v).join("\n");
  const secret = await hmac(new TextEncoder().encode("WebAppData"), token);
  params.set("hash", hex(await hmac(new Uint8Array(secret), check)));
  return params.toString();
}

Deno.test("accepts valid signed Telegram initData", async () => {
  const data = await signedData({ auth_date: String(now), user: JSON.stringify({ id: 42, username: "tester" }) });
  assertEquals(await verifyTelegramInitData(data, token, now), { id: "42", username: "tester" });
});

Deno.test("rejects modified signature", async () => {
  const data = await signedData({ auth_date: String(now), user: JSON.stringify({ id: 42 }) });
  const tampered = data.replace("id%22%3A42", "id%22%3A43");
  await assertRejects(() => verifyTelegramInitData(tampered, token, now), Error, "invalid_signature");
});

Deno.test("rejects duplicate parameters", async () => {
  const data = await signedData({ auth_date: String(now), user: JSON.stringify({ id: 42 }) });
  await assertRejects(() => verifyTelegramInitData(data + "&auth_date=" + now, token, now), Error, "duplicate_parameter");
});

Deno.test("rejects expired and future-dated data", async () => {
  const expired = await signedData({ auth_date: String(now - 601), user: JSON.stringify({ id: 42 }) });
  const future = await signedData({ auth_date: String(now + 31), user: JSON.stringify({ id: 42 }) });
  await assertRejects(() => verifyTelegramInitData(expired, token, now), Error, "expired_init_data");
  await assertRejects(() => verifyTelegramInitData(future, token, now), Error, "expired_init_data");
});

Deno.test("rejects missing or malformed user identity", async () => {
  const missing = await signedData({ auth_date: String(now) });
  const malformed = await signedData({ auth_date: String(now), user: "{" });
  const invalidId = await signedData({ auth_date: String(now), user: JSON.stringify({ id: 0 }) });
  const nullUser = await signedData({ auth_date: String(now), user: "null" });
  await assertRejects(() => verifyTelegramInitData(missing, token, now), Error, "missing_user");
  await assertRejects(() => verifyTelegramInitData(malformed, token, now), Error, "invalid_user");
  await assertRejects(() => verifyTelegramInitData(invalidId, token, now), Error, "invalid_user_id");
  await assertRejects(() => verifyTelegramInitData(nullUser, token, now), Error, "invalid_user");
});

Deno.test("rejects malformed hash and oversized input", async () => {
  await assertRejects(() => verifyTelegramInitData("auth_date=1&hash=bad", token, now), Error, "invalid_hash");
  await assertRejects(() => verifyTelegramInitData("x".repeat(8193), token, now), Error, "invalid_init_data");
});
