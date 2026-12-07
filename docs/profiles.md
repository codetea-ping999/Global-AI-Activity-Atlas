# Opt-in developer profiles

Profiles are private when first created. The owner chooses their display name,
bio, skills, interests, and collaboration availability. Selecting publication and
saving immediately makes those fields visible in the directory. An independent
checkbox controls whether the directory includes the owner's GitHub profile link.
The public API exposes an Atlas profile ID and only the fields shown in the
directory.

Unchecking publication and saving removes the profile from public reads. Deleting
the Atlas account removes its profile and revokes active sessions on all devices.
Signing out revokes the session for the current device. The directory serves
profile responses with `Cache-Control: private, no-store`.

Atlas uses the GitHub numeric account ID to identify the owner and stores the
current GitHub login to generate the optional contact link. The OAuth flow uses an
authorization code with PKCE and requests an empty scope. Atlas discards the
access token after reading the user's GitHub ID and login. Sessions last 12 hours
and browser-bound sign-in challenges last 10 minutes. Set up a recurring run of
`atlas purge-profile-state` against the profile database to remove expired rows.

## Moderation and repository claims

A signed-in user can report another public profile for spam, impersonation,
harassment, or another concern. A report stores the category and the two Atlas
IDs. Submissions are limited to five distinct profiles per rolling 24 hours.
Repeat submissions for the same profile in that window are accepted without
creating another report. The operator queue lists the subject, reason, and time.
Reports are removed after 30 days by `atlas purge-profile-state` and when either
account is deleted.

Use these commands with the staging database and an operator-managed account.
Review the reported profile at `/api/v1/profiles/<profile-id>` while it is public.

```bash
atlas profile-reports
atlas review-profile-report <report-id> --decision dismiss
atlas review-profile-report <report-id> --decision hide
atlas restore-profile <profile-id>
```

Hiding takes effect in both the directory and the public profile API. The owner
can still edit, unpublish or delete their profile. Restoring clears the hold and
respects the owner's publication setting.

An owner can request review of an indexed, public GitHub repository by entering
its `owner/repository` name. Atlas compares the signed-in GitHub ID with the
numeric owner ID from GitHub's repository metadata. The owner can keep up to ten
requests and can withdraw a request or an approved link. The operator confirms
or rejects each request through the local CLI.

```bash
atlas profile-claims
atlas review-profile-claim <claim-id> --decision approved
atlas review-profile-claim <claim-id> --decision rejected
```

The public directory shows the reviewed repository name, canonical link, and
observation date only while the profile is public, the repository observation is
younger than 72 hours, and the indexed ownership still matches. The repository
name itself reveals the GitHub owner name. The independent contact checkbox
controls the link to the GitHub user profile. Claims are removed with their
owner's Atlas profile or when the corresponding repository leaves the catalog.
See [GitHub repository metadata](https://docs.github.com/en/rest/search/search#search-repositories).

## Restricted staging setup

Apply database migrations with `atlas migrate` and an `ATLAS_DATABASE_URL` for
the staging database. Register a dedicated GitHub OAuth app whose callback URL
is `https://<staging-host>/api/v1/auth/github/callback`. Store its client ID
and secret in the backend environment. The GitHub configuration options are
documented in [Authorizing OAuth apps](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps).

| Setting | Where to set it | Value |
| --- | --- | --- |
| `ATLAS_PROFILES_ENABLED` | Backend and Next.js build and runtime | `1` |
| `ATLAS_PROFILE_ORIGIN` | Backend | HTTPS frontend origin without a path or trailing slash |
| `ATLAS_GITHUB_OAUTH_CLIENT_ID` | Backend | Staging OAuth app client ID |
| `ATLAS_GITHUB_OAUTH_CLIENT_SECRET` | Backend secret store | Staging OAuth app client secret |
| `ATLAS_API_BASE_URL` | Next.js build and runtime | Atlas backend URL reachable from the Next.js host |

The browser uses the frontend origin for the sign-in flow and profile API. Keep
the original browser `Origin` header and pass through response cookies at the
proxy. Start Uvicorn with `--no-access-log` and strip callback query parameters
from frontend proxy and edge logs. Restrict staging access and verify OAuth
login, sign-out and deletion with a dedicated test account before release.

The feature defaults to off. Before public launch, assign moderation ownership,
confirm the report review and correction process, approve backup retention
rules, and verify the registered GitHub OAuth app in staging. Existing catalog
entries gain ownership evidence after a successful GitHub metadata refresh.
