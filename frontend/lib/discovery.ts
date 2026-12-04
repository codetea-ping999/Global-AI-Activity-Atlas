import { atlasApiBase, httpsUrl, isRecord, text } from "./atlas-response";
import {
  type CatalogItem,
  type CatalogRef,
  type FailedSource,
  type Kind,
  type Scope,
  type SearchResult,
  kinds,
  providers,
} from "./catalog";

function strings(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.slice(0, 200).flatMap((entry) => {
    const label = text(entry, 128);
    return label ? [label] : [];
  });
}

function normalize(kind: Kind, raw: unknown): CatalogItem | null {
  if (!isRecord(raw)) return null;
  const id = text(raw.source_id, 250);
  const title = text(raw.title, 600);
  const sourceUrl = httpsUrl(raw.source_url, providers[kind].host);
  if (!id || !title || !sourceUrl) return null;
  const license = kind === "research" ? text(raw.license, 128) : null;
  return {
    id,
    kind,
    title,
    sourceUrl,
    publicationUrl:
      kind === "research"
        ? (httpsUrl(raw.landing_page_url) ?? httpsUrl(raw.doi, "doi.org"))
        : null,
    publishedAt: kind === "research" ? text(raw.publication_date, 64) : null,
    updatedAt: text(
      kind === "research" ? raw.source_updated_date : raw.source_updated_at,
      64,
    ),
    observedAt: text(raw.observed_at, 64),
    licenses: license ? [license] : strings(raw.licenses),
    tags: strings(raw.tags),
    purpose: text(raw.purpose, 400),
    archived: raw.archived === true,
    gated: typeof raw.gated === "boolean" ? raw.gated : null,
  };
}

type SourcePage = { items: CatalogItem[]; failure: FailedSource | null };

async function fetchSource(
  path: string,
  kind: Kind,
  query: string,
  limit: number,
): Promise<SourcePage> {
  try {
    const url = new URL(path, atlasApiBase);
    url.search = new URLSearchParams({
      q: query,
      limit: String(limit),
    }).toString();
    const response = await fetch(url, {
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(8_000),
    });
    if (!response.ok) {
      const retry = response.headers.get("retry-after");
      const seconds =
        retry && /^[0-9]{1,6}$/u.test(retry) ? Number(retry) : null;
      return { items: [], failure: { kind, retryAfter: seconds } };
    }
    const body: unknown = await response.json();
    if (isRecord(body) && Array.isArray(body.items)) {
      const items = body.items.slice(0, limit).flatMap((entry) => {
        const item = normalize(kind, entry);
        return item ? [item] : [];
      });
      return { items, failure: null };
    }
  } catch {
    // Keep provider errors and response bodies on the server.
  }
  return { items: [], failure: { kind, retryAfter: null } };
}

function indexedPath(kind: Kind) {
  return kind === "research"
    ? "/api/v1/research/indexed"
    : `/api/v1/artifacts/${kind}/indexed`;
}

function searchSource(
  kind: Kind,
  query: string,
  limit: number,
): Promise<SourcePage> {
  return fetchSource(`${indexedPath(kind)}/search`, kind, query, limit);
}

export async function resolveCatalogItem({ kind, id }: CatalogRef): Promise<CatalogItem | null> {
  const url = new URL(`${indexedPath(kind)}/item`, atlasApiBase);
  url.searchParams.set("id", id);
  const response = await fetch(url, {
    cache: "no-store",
    redirect: "error",
    signal: AbortSignal.timeout(8_000),
  });
  if (response.status === 404) return null;
  if (!response.ok) throw new Error("Indexed item unavailable");
  const item = normalize(kind, await response.json());
  if (!item || item.id !== id) throw new Error("Invalid indexed item");
  return item;
}

export async function discover(
  query: string,
  scope: Scope,
): Promise<SearchResult> {
  const selected = scope === "all" ? kinds : [scope];
  const limit = scope === "all" ? 6 : 15;
  const pages = await Promise.all(
    selected.map((kind) => searchSource(kind, query, limit)),
  );
  return {
    items: Array.from({ length: limit }, (_, index) =>
      pages.flatMap(({ items }) => (items[index] ? [items[index]] : [])),
    ).flat(),
    failures: pages.flatMap(({ failure }) => (failure ? [failure] : [])),
  };
}
