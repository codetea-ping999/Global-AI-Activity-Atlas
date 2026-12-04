import { atlasApiBase, httpsUrl, isRecord, text } from "./atlas-response";
import { type Kind, isKind, providers } from "./catalog";

const relations = ["same_artifact", "similar_goal", "complementary"] as const;
const reasons = [
  "shared_doi",
  "source_link",
  "shared_terms",
  "embedding_similarity",
] as const;
const fields = ["catalog_metadata", "doi", "purpose"] as const;
const reviews = ["candidate", "confirmed"] as const;
const sources = {
  openalex: providers.research,
  github: providers.repository,
  huggingface: providers.model,
} as const;
const sourceByKind = {
  research: "openalex",
  repository: "github",
  model: "huggingface",
  dataset: "huggingface",
  space: "huggingface",
} as const satisfies Record<Kind, keyof typeof sources>;

function choice<Value extends string>(
  value: unknown,
  choices: readonly Value[],
): Value | undefined {
  return choices.find((entry) => entry === value);
}

function normalizeEvidence(raw: unknown) {
  if (!isRecord(raw)) return null;
  const field = choice(raw.field, fields);
  const observedAt = text(raw.observed_at, 64);
  const value = text(raw.value, 1200);
  if (
    !field ||
    !observedAt ||
    !value ||
    !Number.isFinite(Date.parse(observedAt))
  )
    return null;
  for (const { host, name: sourceName } of Object.values(sources)) {
    const sourceUrl = httpsUrl(raw.source_url, host);
    if (sourceUrl) return { sourceUrl, sourceName, field, observedAt, value };
  }
  return null;
}

function normalizeSuggestion(raw: unknown) {
  if (!isRecord(raw)) return null;
  const kind = raw.kind === "research_work" ? "research" : raw.kind;
  if (typeof kind !== "string" || !isKind(kind)) return null;
  const source = sourceByKind[kind];
  if (raw.source !== source) return null;
  const id = text(raw.source_id, 250);
  const title = text(raw.title, 600);
  const sourceUrl = httpsUrl(raw.source_url, sources[source].host);
  const relation = choice(raw.relation, relations);
  const reason = choice(raw.reason, reasons);
  const status = choice(raw.review_status, reviews);
  if (!id || !title || !sourceUrl || !relation || !reason || !status)
    return null;
  if (!Array.isArray(raw.evidence) || raw.evidence.length !== 2) return null;
  const evidence = raw.evidence.map(normalizeEvidence);
  if (evidence.some((entry) => !entry) ||
      !evidence.some((entry) => entry?.sourceUrl === sourceUrl)) return null;

  const terms = Array.isArray(raw.shared_terms)
    ? raw.shared_terms.slice(0, 8).flatMap((entry) => {
        const term = text(entry, 100);
        return term ? [term] : [];
      })
    : [];
  return {
    id,
    title,
    source,
    sourceUrl,
    relation,
    reason,
    status,
    terms,
    evidence: evidence.flatMap((entry) => (entry ? [entry] : [])),
  };
}

export type RelatedSuggestion = NonNullable<
  ReturnType<typeof normalizeSuggestion>
>;

export async function relatedArtifacts(
  kind: Kind,
  id: string,
): Promise<
  | { state: "ready"; items: RelatedSuggestion[] }
  | { state: "unindexed" | "unavailable" }
> {
  const source = sourceByKind[kind];
  try {
    const url = new URL("/api/v1/relations/suggestions", atlasApiBase);
    url.search = new URLSearchParams({ source, id }).toString();
    const response = await fetch(url, {
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(9_000),
    });
    if (response.status === 404) return { state: "unindexed" };
    if (!response.ok) return { state: "unavailable" };
    const body: unknown = await response.json();
    if (!isRecord(body) || !Array.isArray(body.items))
      return { state: "unavailable" };
    const items = body.items.slice(0, 5).flatMap((entry) => {
      const item = normalizeSuggestion(entry);
      return item ? [item] : [];
    });
    if (body.items.length > 0 && items.length === 0)
      return { state: "unavailable" };
    return { state: "ready", items };
  } catch {
    return { state: "unavailable" };
  }
}

export function reportRelation(
  kind: Kind,
  id: string,
  item: RelatedSuggestion,
) {
  const url = new URL(
    "https://github.com/codetea-ping999/Global-AI-Activity-Atlas/issues/new",
  );
  url.search = new URLSearchParams({
    title: "Review a suggested relationship",
    body: [
      "Indexed item: " + sourceByKind[kind] + " / " + id,
      "Suggested item: " + item.source + " / " + item.id,
      "Relationship: " + item.relation,
      "Sources:",
      ...item.evidence.map(({ sourceUrl }) => "- " + sourceUrl),
      "",
      "Reason for review:",
    ].join("\n"),
  }).toString();
  return url.href;
}
