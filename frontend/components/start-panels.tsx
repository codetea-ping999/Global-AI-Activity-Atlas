import {
  ArrowRight,
  Bot,
  Code2,
  Database,
  ExternalLink,
  FileText,
  Globe2,
  ShieldCheck,
} from "lucide-react";
import Link from "next/link";
import { type Locale, type Scope, searchHref, topics } from "../lib/catalog";
import { strings } from "../lib/locale";

const topicIcons = { agents: Bot, retrieval: Database, security: ShieldCheck };

export function StartPanels({
  locale,
  scope,
}: {
  locale: Locale;
  scope: Scope;
}) {
  const t = strings[locale];
  return (
    <>
      <section className="section" aria-labelledby="topics-heading">
        <div className="section-heading">
          <h2 id="topics-heading">{t.topicTitle}</h2>
        </div>
        <div className="topic-grid">
          {topics.map((entry) => {
            const Icon = topicIcons[entry.id];
            const [title, description] = t.topics[entry.id];
            return (
              <Link
                key={entry.id}
                href={searchHref(locale, entry.query, scope, entry.id)}
                prefetch={false}
                className={`topic-card topic-${entry.id}`}
              >
                <span className="icon-tile">
                  <Icon size={23} aria-hidden="true" />
                </span>
                <span className="topic-copy">
                  <strong>{title}</strong>
                  <span>{description}</span>
                </span>
                <ArrowRight
                  className="topic-arrow"
                  size={19}
                  aria-hidden="true"
                />
              </Link>
            );
          })}
        </div>
      </section>
      <section
        className="section sources-section"
        aria-labelledby="sources-heading"
      >
        <div className="section-heading">
          <h2 id="sources-heading">{t.sourceTitle}</h2>
        </div>
        <div className="source-grid">
          {(
            [
              ["OpenAlex", t.researchSource, "https://openalex.org", FileText],
              ["GitHub", t.repositorySource, "https://github.com", Code2],
              ["Hugging Face", t.hubSource, "https://huggingface.co", Globe2],
            ] as const
          ).map(([name, description, href, Icon]) => (
            <a key={name} className="source-card" href={href}>
              <Icon size={20} aria-hidden="true" />
              <span>
                <strong>{name}</strong>
                <span>{description}</span>
              </span>
              <ExternalLink
                size={14}
                className="source-arrow"
                aria-hidden="true"
              />
            </a>
          ))}
        </div>
      </section>
    </>
  );
}
