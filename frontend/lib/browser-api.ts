import type { CatalogItem, CatalogRef, Scope, SearchResult } from "./catalog";

export async function requestCatalogItem(
  { kind, id }: CatalogRef,
  signal: AbortSignal,
): Promise<CatalogItem | null> {
  const params = new URLSearchParams({ kind, id });
  const response = await fetch(`/api/catalog/item?${params}`, { signal });
  if (response.status === 404) return null;
  if (!response.ok) throw new Error("Catalog unavailable");
  return await response.json();
}

export async function requestSearch(
  query: string,
  scope: Scope,
  signal: AbortSignal,
): Promise<SearchResult> {
  const params = new URLSearchParams({ q: query, kind: scope });
  const response = await fetch(`/api/discover?${params}`, { signal });
  if (!response.ok) throw new Error("Search failed");
  return await response.json();
}
