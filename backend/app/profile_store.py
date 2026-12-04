"""Persistence for consent-based profiles and short-lived session state."""

import hashlib
from datetime import timedelta
from typing import Annotated, Literal
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import DictRow
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from app.profile_claims import ClaimedRepository
from app.public_catalog import CATALOG_RETENTION

CHALLENGE_AGE = timedelta(minutes=10)
SESSION_AGE = timedelta(hours=12)
_MAX_CHALLENGES = 1_000
_CHALLENGE_LOCK = 7649372211834


class ProfileInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    display_name: Annotated[str, Field(min_length=1, max_length=80)]
    bio: Annotated[str, Field(max_length=600)] = ""
    skills: list[Annotated[str, Field(min_length=1, max_length=32)]] = Field(
        default_factory=list, max_length=8
    )
    interests: list[Annotated[str, Field(min_length=1, max_length=32)]] = Field(
        default_factory=list, max_length=8
    )
    collaboration: Literal["open", "limited", "unavailable"] = "unavailable"
    is_public: StrictBool = False
    share_github_link: StrictBool = False

    @field_validator("display_name")
    @classmethod
    def display_name_is_printable(cls, value: str) -> str:
        if not value.isprintable():
            raise ValueError("Display name must contain printable characters")
        return value

    @field_validator("bio")
    @classmethod
    def bio_is_printable(cls, value: str) -> str:
        if any(not char.isprintable() and char != "\n" for char in value):
            raise ValueError("About text must contain printable characters")
        return value

    @field_validator("skills", "interests")
    @classmethod
    def unique_tags(cls, values: list[str]) -> list[str]:
        if any(not value.isprintable() for value in values):
            raise ValueError("Tags must contain printable characters")
        if len({value.casefold() for value in values}) != len(values):
            raise ValueError("Tags must be unique")
        return values


class PublicProfile(BaseModel):
    id: UUID
    display_name: str
    bio: str
    skills: list[str]
    interests: list[str]
    collaboration: Literal["open", "limited", "unavailable"]
    contact_url: str | None
    repositories: list[ClaimedRepository]


class ProfileSettings(BaseModel):
    id: UUID
    profile: ProfileInput | None
    moderation_hidden: bool = False


_PUBLIC_COLUMNS = """p.account_id AS id, p.display_name, p.bio, p.skills, p.interests,
    p.collaboration, CASE WHEN p.share_github_link
        THEN 'https://github.com/' || a.github_login END AS contact_url,
    coalesce(links.repositories, '[]'::jsonb) AS repositories"""

_PUBLIC_REPOSITORIES = """LEFT JOIN LATERAL (
    SELECT jsonb_agg(jsonb_build_object(
        'title', r.title, 'url', r.canonical_url, 'observed_at', r.observed_at
    ) ORDER BY r.title, r.id) AS repositories
    FROM profile_repository_claims c JOIN artifacts r ON r.id = c.artifact_id
    WHERE c.account_id = p.account_id AND c.status = 'approved' AND NOT r.is_pulled
      AND r.github_owner_id = a.github_id AND r.observed_at > statement_timestamp() - %s
) AS links ON true"""


def digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("ascii")).digest()


async def issue_challenge(
    db: AsyncConnection[DictRow], state: str, browser: str, verifier: str, locale: str
) -> bool:
    async with db.transaction():
        await db.execute("SELECT pg_advisory_xact_lock(%s)", (_CHALLENGE_LOCK,))
        await db.execute(
            "DELETE FROM profile_oauth_challenges WHERE expires_at <= statement_timestamp() "
            "OR browser_hash = %s",
            (digest(browser),),
        )
        cursor = await db.execute(
            """INSERT INTO profile_oauth_challenges
                   (state_hash, browser_hash, verifier, locale, expires_at)
               SELECT %s, %s, %s, %s, statement_timestamp() + %s
               WHERE (SELECT count(*) FROM profile_oauth_challenges) < %s""",
            (
                digest(state),
                digest(browser),
                verifier,
                locale,
                CHALLENGE_AGE,
                _MAX_CHALLENGES,
            ),
        )
        return cursor.rowcount == 1


async def consume_challenge(
    db: AsyncConnection[DictRow], state: str, browser: str
) -> tuple[str, str] | None:
    cursor = await db.execute(
        """DELETE FROM profile_oauth_challenges
           WHERE state_hash = %s AND browser_hash = %s
             AND expires_at > statement_timestamp()
           RETURNING verifier, locale""",
        (digest(state), digest(browser)),
    )
    row = await cursor.fetchone()
    return (row["verifier"], row["locale"]) if row else None


async def start_session(
    db: AsyncConnection[DictRow],
    github_id: int,
    login: str,
    token: str,
    previous_token: str | None,
) -> None:
    async with db.transaction():
        result = await db.execute(
            """INSERT INTO profile_accounts (github_id, github_login) VALUES (%s, %s)
               ON CONFLICT (github_id) DO UPDATE SET github_login = excluded.github_login
               RETURNING id""",
            (github_id, login),
        )
        account = await result.fetchone()
        assert account is not None
        if previous_token:
            await logout(db, previous_token)
        await db.execute(
            """INSERT INTO profile_sessions (token_hash, account_id, expires_at)
               VALUES (%s, %s, statement_timestamp() + %s)""",
            (digest(token), account["id"], SESSION_AGE),
        )


async def session_account(db: AsyncConnection[DictRow], token: str) -> UUID | None:
    cursor = await db.execute(
        """SELECT account_id FROM profile_sessions
           WHERE token_hash = %s AND expires_at > statement_timestamp()""",
        (digest(token),),
    )
    row = await cursor.fetchone()
    return row["account_id"] if row else None


async def logout(db: AsyncConnection[DictRow], token: str) -> None:
    await db.execute(
        "DELETE FROM profile_sessions WHERE token_hash = %s", (digest(token),)
    )


async def purge_expired_profile_state(db: AsyncConnection[DictRow]) -> dict[str, int]:
    async with db.transaction():
        sessions = await db.execute(
            "DELETE FROM profile_sessions WHERE expires_at <= statement_timestamp()"
        )
        challenges = await db.execute(
            "DELETE FROM profile_oauth_challenges WHERE expires_at <= statement_timestamp()"
        )
        reports = await db.execute(
            "DELETE FROM profile_reports WHERE created_at <= statement_timestamp() - interval '30 days'"
        )
    return {
        "sessions": sessions.rowcount,
        "challenges": challenges.rowcount,
        "reports": reports.rowcount,
    }


async def own_profile(db: AsyncConnection[DictRow], account: UUID) -> ProfileSettings:
    cursor = await db.execute(
        """SELECT display_name, bio, skills, interests, collaboration, is_public,
                  share_github_link, moderation_hidden
           FROM developer_profiles WHERE account_id = %s""",
        (account,),
    )
    row = await cursor.fetchone()
    if row is None:
        return ProfileSettings(id=account, profile=None)
    hidden = row.pop("moderation_hidden")
    return ProfileSettings(
        id=account, profile=ProfileInput.model_validate(row), moderation_hidden=hidden
    )


async def save_profile(
    db: AsyncConnection[DictRow], account: UUID, values: ProfileInput
) -> bool | None:
    cursor = await db.execute(
        """INSERT INTO developer_profiles (
               account_id, display_name, bio, skills, interests, collaboration,
               is_public, share_github_link
           ) VALUES (%(account)s, %(display_name)s, %(bio)s, %(skills)s, %(interests)s,
                     %(collaboration)s, %(is_public)s, %(share_github_link)s)
           ON CONFLICT (account_id) DO UPDATE SET
               display_name = excluded.display_name, bio = excluded.bio,
               skills = excluded.skills, interests = excluded.interests,
               collaboration = excluded.collaboration, is_public = excluded.is_public,
               share_github_link = excluded.share_github_link,
               updated_at = statement_timestamp()
           WHERE NOT excluded.is_public
              OR developer_profiles.updated_at <= statement_timestamp() - interval '2 seconds'
           RETURNING moderation_hidden""",
        {"account": account, **values.model_dump()},
    )
    row = await cursor.fetchone()
    return row["moderation_hidden"] if row else None


async def delete_account(db: AsyncConnection[DictRow], account: UUID) -> None:
    await db.execute("DELETE FROM profile_accounts WHERE id = %s", (account,))


async def public_profile(
    db: AsyncConnection[DictRow], account: UUID
) -> PublicProfile | None:
    cursor = await db.execute(
        f"""SELECT {_PUBLIC_COLUMNS}
            FROM developer_profiles p JOIN profile_accounts a ON a.id = p.account_id
            {_PUBLIC_REPOSITORIES}
            WHERE p.is_public AND NOT p.moderation_hidden AND p.account_id = %s""",
        (CATALOG_RETENTION, account),
    )
    row = await cursor.fetchone()
    return PublicProfile.model_validate(row) if row else None


async def public_profiles(
    db: AsyncConnection[DictRow], limit: int
) -> list[PublicProfile]:
    cursor = await db.execute(
        f"""SELECT {_PUBLIC_COLUMNS}
            FROM developer_profiles p JOIN profile_accounts a ON a.id = p.account_id
            {_PUBLIC_REPOSITORIES}
            WHERE p.is_public AND NOT p.moderation_hidden
            ORDER BY p.updated_at DESC, p.account_id LIMIT %s""",
        (CATALOG_RETENTION, limit),
    )
    return [PublicProfile.model_validate(row) for row in await cursor.fetchall()]
