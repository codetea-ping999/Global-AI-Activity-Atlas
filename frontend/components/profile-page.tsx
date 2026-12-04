"use client";

import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { httpsUrl } from "../lib/atlas-response";
import type { Locale } from "../lib/catalog";
import styles from "./profile-page.module.css";
import { PublicRepositories, RepositoryClaims } from "./repository-claims";
import type { ClaimedRepository } from "./repository-claims";

const directoryUrl = "/api/v1/profiles";
const settingsUrl = `${directoryUrl}/me`;
const collaborationOptions = ["open", "limited", "unavailable"] as const;
const reportReasons = ["spam", "impersonation", "harassment", "other"] as const;
type Collaboration = (typeof collaborationOptions)[number];

type Profile = {
  display_name: string;
  bio: string;
  skills: string[];
  interests: string[];
  collaboration: Collaboration;
};
type Settings = Profile & { is_public: boolean; share_github_link: boolean };
type Account = {
  id: string;
  profile: Settings | null;
  moderation_hidden: boolean;
};
type PublicProfile = Profile & {
  id: string;
  contact_url: string | null;
  repositories: ClaimedRepository[];
};

const empty: Settings = {
  display_name: "",
  bio: "",
  skills: [],
  interests: [],
  collaboration: "unavailable",
  is_public: false,
  share_github_link: false,
};

const copy = {
  en: {
    title: "Developer profiles",
    intro: "Browse public profiles and see who is open to collaboration.",
    edit: "Your profile",
    signIn: "Sign in with GitHub",
    signInHint: "Sign in to create a profile. You choose when to publish it.",
    loading: "Loading…",
    unavailable: "Could not load your profile. Reload the page to try again.",
    displayName: "Display name",
    bio: "About you",
    skills: "Skills",
    interests: "Interests",
    tags: "One per line. Up to 8 entries, 32 characters each.",
    collaboration: "Collaboration",
    options: {
      open: "Open to collaboration",
      limited: "Limited availability",
      unavailable: "Unavailable",
    },
    publish: "Show my profile in the public directory",
    contact: "Show a link to my GitHub profile when published",
    save: "Save profile",
    logout: "Sign out",
    remove: "Delete my account",
    confirm:
      "Delete your Atlas account and profile? This signs you out on all devices.",
    savedPrivate: "Saved. Your profile is private.",
    savedPublic: "Saved. Your profile is public.",
    held: "Your profile is hidden from the directory following a moderation review.",
    savedHeld:
      "Saved. Your profile remains hidden following a moderation review.",
    signedOut: "Signed out.",
    removed: "Account and profile deleted.",
    retry: "Wait a moment before publishing again.",
    invalid:
      "Check your display name, bio, and tag limits. Tags must be unique.",
    expired: "Your session has expired. Sign in again to make changes.",
    failed: "The change could not be saved. Try again.",
    directory: "Public directory",
    directoryError: "The directory is temporarily unavailable.",
    noProfiles: "No public profiles yet.",
    github: "GitHub profile",
    report: "Report profile",
    reportSignIn: "Sign in to report a public profile",
    reportReason: "Reason for the report",
    reportReasons: {
      spam: "Spam",
      impersonation: "Impersonation",
      harassment: "Harassment",
      other: "Other",
    },
    selectReason: "Select a reason",
    sendReport: "Send report",
    reportSent: "Report received.",
    reportLimit: "You’ve reached the daily report limit.",
    reportMissing: "This profile is no longer public.",
    reportFailed: "Could not submit the report. Try again.",
  },
  ja: {
    title: "開発者プロフィール",
    intro: "公開プロフィールで、開発者のスキルや協業の受付状況を確認できます。",
    edit: "自分のプロフィール",
    signIn: "GitHub でログイン",
    signInHint:
      "ログインするとプロフィールを作成できます。公開するタイミングは自分で選べます。",
    loading: "読み込み中…",
    unavailable:
      "プロフィールを読み込めませんでした。ページを再読み込みしてください。",
    displayName: "表示名",
    bio: "自己紹介",
    skills: "スキル",
    interests: "関心のある分野",
    tags: "1 行に 1 件、各 32 文字以内で最大 8 件まで入力できます。",
    collaboration: "協業の受付状況",
    options: {
      open: "協業を受付中",
      limited: "条件により受付中",
      unavailable: "受付停止中",
    },
    publish: "公開一覧にプロフィールを掲載する",
    contact: "公開時に自分の GitHub プロフィールへのリンクを表示する",
    save: "プロフィールを保存",
    logout: "ログアウト",
    remove: "アカウントを削除",
    confirm:
      "Atlas のアカウントとプロフィールを削除しますか？すべての端末でログアウトします。",
    savedPrivate: "保存しました。プロフィールは非公開です。",
    savedPublic: "保存しました。プロフィールは公開中です。",
    held: "運営による確認の結果、プロフィールは公開一覧に表示されていません。",
    savedHeld:
      "保存しました。運営による確認により、プロフィールは引き続き非公開です。",
    signedOut: "ログアウトしました。",
    removed: "アカウントとプロフィールを削除しました。",
    retry: "少し待ってから、もう一度公開してください。",
    invalid:
      "表示名、自己紹介、タグの入力条件を確認してください。タグの重複は登録できません。",
    expired:
      "セッションの期限が切れました。変更するには再度ログインしてください。",
    failed: "変更を保存できませんでした。もう一度お試しください。",
    directory: "公開プロフィール一覧",
    directoryError: "公開一覧を読み込めませんでした。",
    noProfiles: "公開されているプロフィールはまだありません。",
    github: "GitHub プロフィール",
    report: "プロフィールを通報",
    reportSignIn: "公開プロフィールを通報するにはログインしてください",
    reportReason: "通報理由",
    reportReasons: {
      spam: "スパム",
      impersonation: "なりすまし",
      harassment: "嫌がらせ",
      other: "その他",
    },
    selectReason: "理由を選択",
    sendReport: "通報を送信",
    reportSent: "通報を受け付けました。",
    reportLimit: "1 日の通報上限に達しました。",
    reportMissing: "このプロフィールは現在公開されていません。",
    reportFailed: "通報を送信できませんでした。もう一度お試しください。",
  },
};

async function loadDirectory(signal?: AbortSignal): Promise<PublicProfile[]> {
  const response = await fetch(directoryUrl, { signal });
  if (!response.ok) throw new Error("Directory unavailable");
  return response.json();
}

function tags(value: FormDataEntryValue | null): string[] {
  return String(value ?? "")
    .split(/\r?\n/u)
    .map((tag) => tag.trim())
    .filter(Boolean);
}

function ReportForm({
  profile,
  locale,
}: {
  profile: PublicProfile;
  locale: Locale;
}) {
  const t = copy[locale];
  const [pending, setPending] = useState(false);
  const [outcome, setOutcome] = useState<number>();

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const reason = new FormData(event.currentTarget).get("reason");
    setPending(true);
    try {
      const response = await fetch(
        `${directoryUrl}/${encodeURIComponent(profile.id)}/reports`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ reason }),
        },
      );
      setOutcome(response.status);
    } catch {
      setOutcome(0);
    } finally {
      setPending(false);
    }
  }

  const messages: Partial<Record<number, string>> = {
    202: t.reportSent,
    401: t.expired,
    404: t.reportMissing,
    429: t.reportLimit,
  };

  return (
    <details className={styles.report}>
      <summary>{t.report}</summary>
      {outcome !== 202 && (
        <form onSubmit={send}>
          <fieldset disabled={pending} className={styles.fields}>
            <label>
              {t.reportReason}
              <select name="reason" required defaultValue="">
                <option value="" disabled>
                  {t.selectReason}
                </option>
                {reportReasons.map((reason) => (
                  <option key={reason} value={reason}>
                    {t.reportReasons[reason]}
                  </option>
                ))}
              </select>
            </label>
            <div>
              <button className="button button-outline">{t.sendReport}</button>
            </div>
          </fieldset>
        </form>
      )}
      <p role="status">
        {outcome !== undefined && (messages[outcome] ?? t.reportFailed)}
      </p>
    </details>
  );
}

export function ProfilePage({ locale }: { locale: Locale }) {
  const t = copy[locale];
  const [settings, setSettings] = useState<Settings | null>();
  const [accountId, setAccountId] = useState<string>();
  const [moderationHidden, setModerationHidden] = useState(false);
  const [settingsFailed, setSettingsFailed] = useState(false);
  const [directory, setDirectory] = useState<PublicProfile[] | null>();
  const [directoryVersion, refreshDirectory] = useState(0);
  const [pending, setPending] = useState(false);
  const [feedback, setFeedback] = useState<{
    message: string;
    error: boolean;
  }>();

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    async function loadSettings() {
      try {
        const response = await fetch(settingsUrl, { signal });
        if (response.status === 401) {
          setSettings(null);
        } else if (response.ok) {
          const { id, profile, moderation_hidden }: Account =
            await response.json();
          setAccountId(id);
          setModerationHidden(moderation_hidden);
          setSettings(profile ?? empty);
        } else {
          setSettingsFailed(true);
        }
      } catch {
        if (!signal.aborted) setSettingsFailed(true);
      }
    }
    void loadSettings();
    return () => controller.abort();
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    void loadDirectory(signal).then(
      (profiles) => {
        if (!signal.aborted) setDirectory(profiles);
      },
      () => {
        if (!signal.aborted) setDirectory(null);
      },
    );
    return () => controller.abort();
  }, [directoryVersion]);

  async function change(
    action: "save" | "logout" | "delete",
    values?: Settings,
  ) {
    if (pending) return;
    setPending(true);
    setFeedback(undefined);
    try {
      const response = await fetch(
        action === "logout" ? "/api/v1/auth/logout" : settingsUrl,
        {
          method:
            action === "save" ? "PUT" : action === "logout" ? "POST" : "DELETE",
          headers: values ? { "Content-Type": "application/json" } : undefined,
          body: values ? JSON.stringify(values) : undefined,
        },
      );
      if (!response.ok) {
        const { status } = response;
        if (status === 401) {
          setSettings(null);
          setAccountId(undefined);
        }
        setFeedback({
          error: true,
          message:
            status === 401
              ? t.expired
              : status === 422
                ? t.invalid
                : status === 429
                  ? t.retry
                  : t.failed,
        });
        return;
      }
      if (action === "save" && values) {
        const { profile, moderation_hidden }: Account = await response.json();
        setSettings(profile ?? empty);
        setModerationHidden(moderation_hidden);
        setFeedback({
          error: false,
          message: values.is_public
            ? moderation_hidden
              ? t.savedHeld
              : t.savedPublic
            : t.savedPrivate,
        });
      } else {
        setSettings(null);
        setAccountId(undefined);
        setFeedback({
          error: false,
          message: action === "delete" ? t.removed : t.signedOut,
        });
      }
      if (action !== "logout") refreshDirectory((version) => version + 1);
    } catch {
      setFeedback({ error: true, message: t.failed });
    } finally {
      setPending(false);
    }
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const collaboration = collaborationOptions.find(
      (option) => option === data.get("collaboration"),
    );
    void change("save", {
      display_name: String(data.get("display_name") ?? ""),
      bio: String(data.get("bio") ?? ""),
      skills: tags(data.get("skills")),
      interests: tags(data.get("interests")),
      collaboration: collaboration ?? "unavailable",
      is_public: data.has("is_public"),
      share_github_link: data.has("share_github_link"),
    });
  }

  return (
    <div className={`inner-page ${styles.page}`}>
      <header>
        <h1>{t.title}</h1>
        <p>{t.intro}</p>
      </header>
      <section className={styles.panel} aria-labelledby="profile-settings">
        <h2 id="profile-settings">{t.edit}</h2>
        <div aria-live="polite">
          {feedback && (
            <p className={feedback.error ? styles.error : styles.notice}>
              {feedback.message}
            </p>
          )}
        </div>
        {settingsFailed ? (
          <p role="alert" className={styles.error}>
            {t.unavailable}
          </p>
        ) : settings === undefined ? (
          <p role="status">{t.loading}</p>
        ) : settings === null ? (
          <form
            method="post"
            action={`/api/v1/auth/github/start?locale=${locale}`}
          >
            <p>{t.signInHint}</p>
            <button className="button button-dark">{t.signIn}</button>
          </form>
        ) : (
          <form onSubmit={save}>
            {moderationHidden && <p className={styles.notice}>{t.held}</p>}
            <fieldset disabled={pending} className={styles.fields}>
              <label>
                {t.displayName}
                <input
                  name="display_name"
                  defaultValue={settings.display_name}
                  required
                  maxLength={80}
                />
              </label>
              <label>
                {t.bio}
                <textarea
                  name="bio"
                  defaultValue={settings.bio}
                  maxLength={600}
                  rows={3}
                />
              </label>
              <p id="profile-tags" className={styles.hint}>
                {t.tags}
              </p>
              <div className={styles.tagFields}>
                <label>
                  {t.skills}
                  <textarea
                    name="skills"
                    defaultValue={settings.skills.join("\n")}
                    aria-describedby="profile-tags"
                    rows={3}
                  />
                </label>
                <label>
                  {t.interests}
                  <textarea
                    name="interests"
                    defaultValue={settings.interests.join("\n")}
                    aria-describedby="profile-tags"
                    rows={3}
                  />
                </label>
              </div>
              <label>
                {t.collaboration}
                <select
                  name="collaboration"
                  defaultValue={settings.collaboration}
                >
                  {collaborationOptions.map((option) => (
                    <option value={option} key={option}>
                      {t.options[option]}
                    </option>
                  ))}
                </select>
              </label>
              <label className={styles.check}>
                <input
                  type="checkbox"
                  name="is_public"
                  defaultChecked={settings.is_public}
                />
                {t.publish}
              </label>
              <label className={styles.check}>
                <input
                  type="checkbox"
                  name="share_github_link"
                  defaultChecked={settings.share_github_link}
                />
                {t.contact}
              </label>
              <div className={styles.actions}>
                <button className="button button-dark" type="submit">
                  {t.save}
                </button>
                <button
                  className="button button-outline"
                  type="button"
                  onClick={() => void change("logout")}
                >
                  {t.logout}
                </button>
                <button
                  className={`button button-outline ${styles.error}`}
                  type="button"
                  onClick={() => {
                    if (window.confirm(t.confirm)) void change("delete");
                  }}
                >
                  {t.remove}
                </button>
              </div>
            </fieldset>
          </form>
        )}
      </section>
      {settings && settings !== empty && (
        <RepositoryClaims
          locale={locale}
          onChange={() => refreshDirectory((version) => version + 1)}
        />
      )}
      <section aria-labelledby="profile-directory" aria-live="polite">
        <h2 id="profile-directory">{t.directory}</h2>
        {!!directory?.length && settings === null && (
          <p>
            <a className={styles.reportLink} href="#profile-settings">
              {t.reportSignIn}
            </a>
          </p>
        )}
        {directory === undefined && <p>{t.loading}</p>}
        {directory === null && (
          <p className={styles.error}>{t.directoryError}</p>
        )}
        {directory?.length === 0 && <p>{t.noProfiles}</p>}
        {!!directory?.length && (
          <ul className={styles.directory}>
            {directory.map((profile) => {
              const contact = httpsUrl(profile.contact_url, "github.com");
              return (
                <li className={styles.panel} key={profile.id}>
                  <h3>{profile.display_name}</h3>
                  <p className={styles.hint}>
                    {t.options[profile.collaboration]}
                  </p>
                  {profile.bio && <p className={styles.bio}>{profile.bio}</p>}
                  {(profile.skills.length > 0 ||
                    profile.interests.length > 0) && (
                    <dl>
                      {profile.skills.length > 0 && (
                        <div>
                          <dt>{t.skills}</dt>
                          <dd>{profile.skills.join(", ")}</dd>
                        </div>
                      )}
                      {profile.interests.length > 0 && (
                        <div>
                          <dt>{t.interests}</dt>
                          <dd>{profile.interests.join(", ")}</dd>
                        </div>
                      )}
                    </dl>
                  )}
                  {contact && (
                    <a href={contact} rel="noreferrer">
                      {t.github}
                    </a>
                  )}
                  <PublicRepositories
                    locale={locale}
                    repositories={profile.repositories ?? []}
                  />
                  {accountId && accountId !== profile.id && (
                    <ReportForm profile={profile} locale={locale} />
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
}
