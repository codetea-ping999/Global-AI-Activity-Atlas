import { notFound } from "next/navigation";
import { Suspense } from "react";
import { ItemDetails } from "../../../../components/item-details";
import { RelatedArtifactsPending, RelatedArtifactsSection } from "../../../../components/related-artifacts";
import { isKind, isLocale, searchHref, topics } from "../../../../lib/catalog";

export default async function Page({
  params,
  searchParams,
}: {
  params: Promise<{ locale: string; kind: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { locale, kind } = await params;
  const { id, q, from, topic } = await searchParams;
  if (
    !isLocale(locale) ||
    !isKind(kind) ||
    typeof id !== "string" ||
    !id ||
    id.length > 250
  )
    notFound();
  const query = typeof q === "string" ? q.trim().slice(0, 200) : "";
  const priorScope = typeof from === "string" && isKind(from) ? from : "all";
  const activeTopic = topics.find(
    (entry) => entry.id === topic && entry.query === query,
  )?.id;
  return (
    <ItemDetails
      key={JSON.stringify([kind, id])}
      locale={locale}
      kind={kind}
      id={id}
      back={searchHref(locale, query, priorScope, activeTopic)}
    >
      <Suspense fallback={<RelatedArtifactsPending locale={locale} />}>
        <RelatedArtifactsSection locale={locale} kind={kind} id={id} />
      </Suspense>
    </ItemDetails>
  );
}
