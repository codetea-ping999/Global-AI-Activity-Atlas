export const kinds = [
  "research",
  "repository",
  "model",
  "dataset",
  "space",
] as const;
export type Kind = (typeof kinds)[number];
export type Scope = Kind | "all";
export type Locale = "en" | "ja";

export const providers = {
  research: {
    name: "OpenAlex",
    host: "openalex.org",
    url: "https://openalex.org",
  },
  repository: { name: "GitHub", host: "github.com", url: "https://github.com" },
  model: {
    name: "Hugging Face",
    host: "huggingface.co",
    url: "https://huggingface.co/models",
  },
  dataset: {
    name: "Hugging Face",
    host: "huggingface.co",
    url: "https://huggingface.co/datasets",
  },
  space: {
    name: "Hugging Face",
    host: "huggingface.co",
    url: "https://huggingface.co/spaces",
  },
} as const;

export type CatalogItem = {
  id: string;
  kind: Kind;
  title: string;
  sourceUrl: string;
  publicationUrl: string | null;
  publishedAt: string | null;
  updatedAt: string | null;
  observedAt: string | null;
  licenses: string[];
  tags: string[];
  purpose: string | null;
  archived: boolean;
  gated: boolean | null;
};
export type CatalogRef = Pick<CatalogItem, "kind" | "id">;

export type FailedSource = {
  kind: Kind;
  retryAfter: number | null;
};

export type SearchResult = { items: CatalogItem[]; failures: FailedSource[] };

export const topics = [
  { id: "agents", query: "AI agents" },
  { id: "retrieval", query: "RAG" },
  { id: "security", query: "agent security" },
] as const;

export function isLocale(locale: string): locale is Locale {
  return locale === "en" || locale === "ja";
}

export function isKind(kind: string): kind is Kind {
  return kinds.some((candidate) => candidate === kind);
}

export function searchHref(
  locale: Locale,
  query: string,
  scope: Scope,
  topic?: string,
) {
  const params = new URLSearchParams();
  if (query) params.set("q", query);
  if (scope !== "all") params.set("kind", scope);
  if (topic) params.set("topic", topic);
  return `/${locale}${params.size ? `?${params}` : ""}`;
}

export function detailHref(
  locale: Locale,
  item: CatalogItem,
  query: string,
  scope: Scope,
  topic?: string,
) {
  const params = new URLSearchParams({ id: item.id, q: query, from: scope });
  if (topic) params.set("topic", topic);
  return `/${locale}/details/${item.kind}?${params}`;
}

export function isCatalogRef(value: unknown): value is CatalogRef {
  if (!value || typeof value !== "object") return false;
  const ref = value as Partial<CatalogRef>;
  return typeof ref.kind === "string" && isKind(ref.kind) &&
    typeof ref.id === "string" && ref.id.length > 0 && ref.id.length <= 250 &&
    !/[\u0000-\u001f\u007f]/u.test(ref.id);
}

export function itemKey(item: CatalogRef) {
  return `${item.kind}:${item.id}`;
}

export function displayDate(
  value: string | null,
  locale: Locale,
): string | null {
  if (!value || !Number.isFinite(Date.parse(value))) return null;
  return new Intl.DateTimeFormat(locale === "ja" ? "ja-JP" : "en", {
    year: "numeric",
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  }).format(new Date(value));
}
