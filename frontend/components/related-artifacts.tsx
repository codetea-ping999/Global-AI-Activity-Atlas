import { ExternalLink } from "lucide-react";
import { type Kind, type Locale, displayDate } from "../lib/catalog";
import { relatedArtifacts, reportRelation } from "../lib/related";
import styles from "./related-artifacts.module.css";

const copy = {
  en: {
    heading: "Related artifacts",
    pending: "Checking the index for related artifacts…",
    empty: "No related artifacts found in the index.",
    unavailable: "Related artifacts are temporarily unavailable.",
    evidence: "Show source evidence",
    observed: "Observed",
    report: "Report relationship",
    review: { candidate: "Unreviewed", confirmed: "Confirmed" },
    relation: {
      same_artifact: "Possible match",
      similar_goal: "Similar goal",
      complementary: "Complementary artifact",
    },
    reason: {
      shared_doi: "Both records cite the same DOI.",
      source_link: "A source description links to the other artifact.",
      shared_terms: "The source metadata shares terms.",
      embedding_similarity: "The source metadata has similar meaning.",
    },
    field: {
      catalog_metadata: "Catalog metadata",
      doi: "DOI",
      purpose: "Source description",
    },
  },
  ja: {
    heading: "関連資料",
    pending: "インデックスから関連資料を検索中…",
    empty: "インデックスに関連資料が見つかりませんでした。",
    unavailable: "現在、関連資料を取得できません。",
    evidence: "出典と根拠を表示",
    observed: "観測日",
    report: "関連づけを報告",
    review: { candidate: "未確認", confirmed: "確認済み" },
    relation: {
      same_artifact: "同一資料の候補",
      similar_goal: "目的が近い資料",
      complementary: "補完する資料",
    },
    reason: {
      shared_doi: "両方の記録に同じ DOI が掲載されています。",
      source_link: "出典の説明文に、もう一方の資料へのリンクがあります。",
      shared_terms: "出典のメタデータに共通する語句があります。",
      embedding_similarity: "出典のメタデータが意味的に類似しています。",
    },
    field: {
      catalog_metadata: "メタデータ",
      doi: "DOI",
      purpose: "出典の説明文",
    },
  },
};

export function RelatedArtifactsPending({ locale }: { locale: Locale }) {
  return (
    <p className={styles.pending} role="status">
      {copy[locale].pending}
    </p>
  );
}

export async function RelatedArtifactsSection({
  locale,
  kind,
  id,
}: {
  locale: Locale;
  kind: Kind;
  id: string;
}) {
  const t = copy[locale];
  const result = await relatedArtifacts(kind, id);
  if (result.state === "unindexed") return null;
  return (
    <section
      className={styles.section}
      aria-labelledby="related-artifacts-heading"
    >
      <h2 id="related-artifacts-heading">{t.heading}</h2>
      {result.state === "ready" && result.items.length > 0 ? (
        <ul className={styles.items} role="list">
          {result.items.map((item) => (
            <li className={styles.item} key={item.source + "/" + item.id}>
              <p className={styles.label}>
                {t.relation[item.relation]} <span aria-hidden="true">·</span>{" "}
                {t.review[item.status]}
              </p>
              <h3 dir="auto">
                <a href={item.sourceUrl}>
                  {item.title} <ExternalLink size={15} aria-hidden="true" />
                </a>
              </h3>
              <p className={styles.reason}>
                {t.reason[item.reason]}
                {item.reason === "shared_terms" && item.terms.length > 0 && (
                  <>
                    {" "}
                    <bdi>{item.terms.join(", ")}</bdi>
                  </>
                )}
              </p>
              <details>
                <summary>{t.evidence}</summary>
                <ul className={styles.evidence} role="list">
                  {item.evidence.map((entry) => (
                    <li key={entry.sourceUrl + "/" + entry.field}>
                      <p className={styles.label}>
                        <a href={entry.sourceUrl}>{entry.sourceName}</a>{" "}
                        <span aria-hidden="true">·</span> {t.field[entry.field]}{" "}
                        <span aria-hidden="true">·</span> {t.observed}{" "}
                        <time dateTime={entry.observedAt}>
                          {displayDate(entry.observedAt, locale)}
                        </time>
                      </p>
                      <p dir="auto">{entry.value}</p>
                    </li>
                  ))}
                </ul>
                <a
                  className={styles.report}
                  href={reportRelation(kind, id, item)}
                >
                  {t.report} <ExternalLink size={14} aria-hidden="true" />
                </a>
              </details>
            </li>
          ))}
        </ul>
      ) : (
        <p className={styles.reason} role="status">
          {result.state === "unavailable" ? t.unavailable : t.empty}
        </p>
      )}
    </section>
  );
}
