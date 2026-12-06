import { notFound } from "next/navigation";
import { Discovery } from "../../components/discovery";
import { isKind, isLocale, topics } from "../../lib/catalog";

type SearchParams = { [key: string]: string | string[] | undefined };

export default async function DiscoveryPage({
  params,
  searchParams,
}: {
  params: Promise<{ locale: string }>;
  searchParams: Promise<SearchParams>;
}) {
  const { locale } = await params;
  if (!isLocale(locale)) notFound();
  const { q, kind, topic } = await searchParams;
  const query = typeof q === "string" ? q.trim().slice(0, 200) : "";
  const scope = typeof kind === "string" && isKind(kind) ? kind : "all";
  const activeTopic = topics.find(
    (entry) => entry.id === topic && entry.query === query,
  )?.id;
  return (
    <Discovery
      locale={locale}
      query={query}
      scope={scope}
      topic={activeTopic}
    />
  );
}
