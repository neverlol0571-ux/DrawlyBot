import { assertEquals } from "jsr:@std/assert";
import { parseTelegramIds, permissionsForRole, resolveWebAdminRole } from "./roles.ts";

Deno.test("parses only valid positive Telegram IDs", () => {
  assertEquals([...parseTelegramIds("42, 007,0,-1,abc,9007199254740992,42")], ["42", "007"]);
});

Deno.test("developer role takes precedence when allowlists overlap", () => {
  assertEquals(resolveWebAdminRole("42", new Set(["42"]), new Set(["42"])), "developer");
});

Deno.test("client role is assigned only from the client allowlist", () => {
  assertEquals(resolveWebAdminRole("73", new Set(["42"]), new Set(["73"])), "client");
});

Deno.test("unknown and malformed IDs are denied", () => {
  const developers = new Set(["42"]);
  const clients = new Set(["73"]);
  for (const id of ["", "0", "-1", "abc", "9007199254740992", "99"]) {
    assertEquals(resolveWebAdminRole(id, developers, clients), "denied");
  }
});

Deno.test("permissions are derived from the resolved role", () => {
  assertEquals(permissionsForRole("developer"), ["read", "settings", "devices", "backups", "audit", "system_messages"]);
  assertEquals(permissionsForRole("client"), ["read", "devices", "messages", "backups"]);
  assertEquals(permissionsForRole("denied"), []);
});
