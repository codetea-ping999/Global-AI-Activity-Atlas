"use client";

import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { httpsUrl } from "../lib/atlas-response";
import type { Locale } from "../lib/catalog";
import styles from "./profile-page.module.css";

const endpoint = "/api/v1/profiles/me/claims";

export type ClaimedRepository = {
  title: string;
  url: string;
  observed_at: string;
};
type Claim = ClaimedRepository & {
  id: string;
  status: "pending" | "approved" | "rejected";
  eligible: boolean;
};

const copy = {
  en: {
    title: "Link a GitHub repository",
    hint: "Request a review for a public repository you own. Approval shows the repository’s owner and name when your profile is public.",
    repository: "GitHub repository",
    submit: "Request review",
    withdraw: "Withdraw link request",
    loading: "Loading repository claims…",
    unavailable: "Could not load repository claims.",
    requested: "Repository claim submitted for review.",
    withdrawn: "Repository claim withdrawn.",
    noMatch:
      "The Atlas index has no recent ownership record for this repository and your GitHub account.",
    invalid: "Enter the GitHub owner and repository as owner/repository.",
    limit: "Save a profile first or withdraw an existing claim to free a slot.",
    failed: "Could not update the claim. Try again.",
    expired: "Your session has expired. Sign in again.",
    evidence: "Current ownership evidence unavailable",
    status: {
      pending: "Awaiting review",
      approved: "Approved",
      rejected: "Rejected",
    },
    publicTitle: "Reviewed GitHub repositories",
    observed: "Observed",
  },
  ja: {
    title: "GitHub リポジトリを紐付ける",
    hint: "自分が所有する公開リポジトリの審査を申請できます。承認されると、プロフィールの公開時にリポジトリの所有者名と名前が表示されます。",
    repository: "GitHub リポジトリ",
    submit: "審査を申請",
    withdraw: "紐付け申請を取り消す",
    loading: "申請を読み込み中…",
    unavailable: "申請を読み込めませんでした。",
    requested: "リポジトリの紐付け申請を受け付けました。",
    withdrawn: "紐付け申請を取り消しました。",
    noMatch:
      "Atlas の索引に、このリポジトリをお使いの GitHub アカウントが所有していると確認できる最新の記録がありません。",
    invalid:
      "GitHub の所有者名とリポジトリ名を owner/repository の形式で入力してください。",
    limit:
      "先にプロフィールを保存するか、既存の申請を取り消してから再度お試しください。",
    failed: "申請を更新できませんでした。もう一度お試しください。",
    expired: "セッションの期限が切れました。再度ログインしてください。",
    evidence: "現時点の所有根拠を確認できません",
    status: { pending: "審査待ち", approved: "承認済み", rejected: "却下" },
    publicTitle: "審査済みの GitHub リポジトリ",
    observed: "確認日",
  },
};

export function RepositoryClaims({
  locale,
  onChange,
}: {
  locale: Locale;
  onChange: () => void;
}) {
  const t = copy[locale];
  const [claims, setClaims] = useState<Claim[] | null>();
  const [repository, setRepository] = useState("");
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState("");
  const [version, refresh] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const response = await fetch(endpoint, { signal: controller.signal });
        if (!response.ok) throw new Error("Claims unavailable");
        const result: Claim[] = await response.json();
        if (!controller.signal.aborted) setClaims(result);
      } catch {
        if (!controller.signal.aborted) setClaims(null);
      }
    }
    void load();
    return () => controller.abort();
  }, [version]);

  async function update(claimId?: string) {
    setPending(true);
    setMessage("");
    try {
      const response = claimId
        ? await fetch(`${endpoint}/${encodeURIComponent(claimId)}`, {
            method: "DELETE",
          })
        : await fetch(endpoint, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ repository }),
          });
      const messages: Partial<Record<number, string>> = {
        202: t.requested,
        204: t.withdrawn,
        401: t.expired,
        404: claimId ? t.failed : t.noMatch,
        409: t.limit,
        422: t.invalid,
      };
      setMessage(messages[response.status] ?? t.failed);
      if (response.ok) {
        if (!claimId) setRepository("");
        refresh((value) => value + 1);
        onChange();
      }
    } catch {
      setMessage(t.failed);
    } finally {
      setPending(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void update();
  }

  return (
    <section className={styles.panel} aria-labelledby="repository-claims">
      <h2 id="repository-claims">{t.title}</h2>
      <p>{t.hint}</p>
      <form onSubmit={submit}>
        <fieldset disabled={pending} className={styles.fields}>
          <label>
            {t.repository}
            <input
              required
              maxLength={140}
              placeholder="owner/repository"
              value={repository}
              onChange={(event) => setRepository(event.target.value)}
            />
          </label>
          <div>
            <button className="button button-outline">{t.submit}</button>
          </div>
        </fieldset>
      </form>
      <p role="status">{message}</p>
      {claims === undefined && <p>{t.loading}</p>}
      {claims === null && <p className={styles.error}>{t.unavailable}</p>}
      {!!claims?.length && (
        <ul className={styles.claims}>
          {claims.map((claim) => (
            <li key={claim.id}>
              <strong>{claim.title}</strong>
              <span>{t.status[claim.status]}</span>
              {!claim.eligible && <span>{t.evidence}</span>}
              <button
                className="button button-outline"
                type="button"
                aria-label={`${t.withdraw} (${claim.title})`}
                disabled={pending}
                onClick={() => void update(claim.id)}
              >
                {t.withdraw}
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function PublicRepositories({
  locale,
  repositories,
}: {
  locale: Locale;
  repositories: ClaimedRepository[];
}) {
  const t = copy[locale];
  const links = repositories.flatMap((repository) => {
    const url = httpsUrl(repository.url, "github.com");
    return url ? [{ ...repository, url }] : [];
  });
  if (links.length === 0) return null;
  return (
    <div className={styles.repositoryList}>
      <h4>{t.publicTitle}</h4>
      <ul>
        {links.map((repository) => (
          <li key={repository.url}>
            <a href={repository.url} rel="noreferrer">
              {repository.title}
            </a>
            <span className={styles.hint}>
              {t.observed}{" "}
              <time dateTime={repository.observed_at}>
                {repository.observed_at.slice(0, 10)}
              </time>
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
