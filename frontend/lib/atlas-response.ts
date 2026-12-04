export const atlasApiBase =
  process.env.ATLAS_API_BASE_URL ?? "http://127.0.0.1:8000";

export const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

export function text(value: unknown, max: number): string | null {
  if (
    typeof value !== "string" ||
    !value.trim() ||
    value.length > max ||
    /[\u0000-\u001f\u007f]/u.test(value)
  ) {
    return null;
  }
  return value;
}

export function httpsUrl(value: unknown, host?: string): string | null {
  const candidate = text(value, 2048);
  if (!candidate) return null;
  try {
    const url = new URL(candidate);
    if (
      url.protocol === "https:" &&
      !url.username &&
      !url.password &&
      (!host || url.host === host)
    ) {
      return url.href;
    }
  } catch {
    return null;
  }
  return null;
}
