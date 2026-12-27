const PUBLIC_PATHS = new Set(["/", "/login", "/register", "/onboarding"]);

export function postAuthPath(from: unknown): string {
  if (typeof from !== "string" || !from.startsWith("/") || from.startsWith("//")) {
    return "/genie";
  }
  const path = from.split("?")[0] ?? from;
  if (PUBLIC_PATHS.has(path)) {
    return "/genie";
  }
  return from;
}
