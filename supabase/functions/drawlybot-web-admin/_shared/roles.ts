export type WebAdminRole = "developer" | "client" | "denied";

export function parseTelegramIds(value: string | undefined): Set<string> {
  return new Set(
    (value || "")
      .split(",")
      .map((part) => part.trim())
      .filter((part) => /^\\d+$/.test(part) && Number.isSafeInteger(Number(part)) && Number(part) > 0),
  );
}

export function resolveWebAdminRole(
  userId: string,
  developerIds: ReadonlySet<string>,
  clientIds: ReadonlySet<string>,
): WebAdminRole {
  if (!/^\\d+$/.test(userId) || !Number.isSafeInteger(Number(userId)) || Number(userId) <= 0) {
    return "denied";
  }
  if (developerIds.has(userId)) return "developer";
  if (clientIds.has(userId)) return "client";
  return "denied";
}

export function permissionsForRole(role: WebAdminRole): string[] {
  if (role === "developer") {
    return ["read", "settings", "devices", "backups", "audit", "system_messages"];
  }
  if (role === "client") return ["read", "devices", "messages", "backups"];
  return [];
}
