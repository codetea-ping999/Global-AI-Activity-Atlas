"""Owner-consented links to indexed public GitHub repositories."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import DictRow
from pydantic import BaseModel

from app.public_catalog import CATALOG_RETENTION

ClaimDecision = Literal["approved", "rejected"]
ClaimStatus = Literal["pending", "approved", "rejected"]
ClaimOutcome = Literal["accepted", "missing", "profile_required", "limit"]


class ClaimedRepository(BaseModel):
    title: str
    url: str
    observed_at: datetime


class RepositoryClaim(ClaimedRepository):
    id: UUID
    status: ClaimStatus
    eligible: bool


_ELIGIBLE = """NOT a.is_pulled AND a.observed_at > statement_timestamp() - %s
    AND a.github_owner_id IS NOT DISTINCT FROM u.github_id"""


async def submit_claim(
    db: AsyncConnection[DictRow], account_id: UUID, repository: str
) -> ClaimOutcome:
    async with db.transaction():
        account = await db.execute(
            """SELECT u.github_id
               FROM developer_profiles p JOIN profile_accounts u ON u.id = p.account_id
               WHERE p.account_id = %s FOR NO KEY UPDATE OF p""",
            (account_id,),
        )
        owner = await account.fetchone()
        if owner is None:
            return "profile_required"
        candidate = await db.execute(
            """SELECT id, github_owner_id FROM artifacts
               WHERE source = 'github' AND kind = 'repository' AND NOT is_pulled
                 AND lower(title) = lower(%s) AND observed_at > statement_timestamp() - %s
               ORDER BY observed_at DESC, id LIMIT 1 FOR KEY SHARE""",
            (repository, CATALOG_RETENTION),
        )
        target = await candidate.fetchone()
        if target is None or target["github_owner_id"] != owner["github_id"]:
            return "missing"
        count = await db.execute(
            """SELECT count(*) AS claims, coalesce(bool_or(artifact_id = %s), false) AS duplicate
               FROM profile_repository_claims WHERE account_id = %s""",
            (target["id"], account_id),
        )
        row = await count.fetchone()
        assert row is not None
        if row["duplicate"]:
            return "accepted"
        if row["claims"] >= 10:
            return "limit"
        await db.execute(
            "INSERT INTO profile_repository_claims (account_id, artifact_id) VALUES (%s, %s)",
            (account_id, target["id"]),
        )
    return "accepted"


async def own_claims(
    db: AsyncConnection[DictRow], account_id: UUID
) -> list[RepositoryClaim]:
    result = await db.execute(
        f"""SELECT c.id, c.status, a.title, a.canonical_url AS url, a.observed_at,
                   ({_ELIGIBLE}) AS eligible
            FROM profile_repository_claims c
            JOIN artifacts a ON a.id = c.artifact_id
            JOIN profile_accounts u ON u.id = c.account_id
            WHERE c.account_id = %s ORDER BY c.created_at, c.id""",
        (CATALOG_RETENTION, account_id),
    )
    return [RepositoryClaim.model_validate(row) for row in await result.fetchall()]


async def withdraw_claim(
    db: AsyncConnection[DictRow], account_id: UUID, claim_id: UUID
) -> bool:
    result = await db.execute(
        "DELETE FROM profile_repository_claims WHERE id = %s AND account_id = %s",
        (claim_id, account_id),
    )
    return result.rowcount == 1


async def pending_claims(db: AsyncConnection[DictRow], limit: int) -> list[DictRow]:
    result = await db.execute(
        f"""SELECT c.id, c.account_id AS profile_id, c.created_at, a.canonical_url AS url,
                   a.observed_at, ({_ELIGIBLE}) AS ownership_matches
            FROM profile_repository_claims c
            JOIN artifacts a ON a.id = c.artifact_id
            JOIN profile_accounts u ON u.id = c.account_id
            WHERE c.status = 'pending' ORDER BY c.created_at, c.id LIMIT %s""",
        (CATALOG_RETENTION, limit),
    )
    return await result.fetchall()


async def review_claim(
    db: AsyncConnection[DictRow], claim_id: UUID, status: ClaimDecision
) -> DictRow | None:
    result = await db.execute(
        f"""UPDATE profile_repository_claims c SET status = %s, decided_at = statement_timestamp()
            FROM artifacts a, profile_accounts u
            WHERE c.id = %s AND c.status = 'pending'
              AND a.id = c.artifact_id AND u.id = c.account_id
              AND (({_ELIGIBLE}) OR %s = 'rejected')
            RETURNING c.id, c.status, c.decided_at""",
        (status, claim_id, CATALOG_RETENTION, status),
    )
    return await result.fetchone()
