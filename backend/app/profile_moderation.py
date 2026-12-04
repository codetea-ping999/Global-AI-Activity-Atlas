"""Accept bounded profile reports and resolve them through the operator CLI."""

from typing import Literal
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import DictRow

ReportReason = Literal["spam", "impersonation", "harassment", "other"]
ReportDecision = Literal["dismiss", "hide"]
ReportOutcome = Literal["accepted", "missing", "throttled"]


async def submit_report(
    db: AsyncConnection[DictRow], reporter: UUID, profile_id: UUID, reason: ReportReason
) -> ReportOutcome:
    if reporter == profile_id:
        return "missing"
    async with db.transaction():
        # Serialize concurrent reports from the same account across API workers.
        account = await db.execute(
            "SELECT id FROM profile_accounts WHERE id = %s FOR NO KEY UPDATE",
            (reporter,),
        )
        if await account.fetchone() is None:
            return "missing"
        target = await db.execute(
            """SELECT account_id FROM developer_profiles
               WHERE account_id = %s AND is_public AND NOT moderation_hidden FOR SHARE""",
            (profile_id,),
        )
        if await target.fetchone() is None:
            return "missing"
        recent = await db.execute(
            """SELECT count(*) AS reports, coalesce(bool_or(profile_id = %s), false) AS duplicate
               FROM profile_reports
               WHERE reporter_id = %s AND created_at > statement_timestamp() - interval '1 day'""",
            (profile_id, reporter),
        )
        limits = await recent.fetchone()
        assert limits is not None
        if limits["duplicate"]:
            return "accepted"
        if limits["reports"] >= 5:
            return "throttled"
        await db.execute(
            """INSERT INTO profile_reports (reporter_id, profile_id, reason)
               VALUES (%s, %s, %s)""",
            (reporter, profile_id, reason),
        )
    return "accepted"


async def pending_reports(db: AsyncConnection[DictRow], limit: int) -> list[DictRow]:
    rows = await db.execute(
        """SELECT id, profile_id, reason, created_at
           FROM profile_reports WHERE decision IS NULL
           ORDER BY created_at, id LIMIT %s""",
        (limit,),
    )
    return await rows.fetchall()


async def resolve_report(
    db: AsyncConnection[DictRow], report_id: UUID, decision: ReportDecision
) -> DictRow | None:
    async with db.transaction():
        # Check the target before updating the report so that deletion and
        # resolution acquire rows in the same order.
        target = await db.execute(
            """SELECT p.account_id
               FROM developer_profiles p JOIN profile_reports r ON r.profile_id = p.account_id
               WHERE r.id = %s AND r.decision IS NULL FOR NO KEY UPDATE OF p""",
            (report_id,),
        )
        profile = await target.fetchone()
        if profile is None:
            return None
        reports = await db.execute(
            """UPDATE profile_reports SET decision = %s, resolved_at = statement_timestamp()
               WHERE id = %s AND decision IS NULL
               RETURNING id, profile_id, decision, resolved_at""",
            (decision, report_id),
        )
        report = await reports.fetchone()
        if report is not None and decision == "hide":
            await db.execute(
                "UPDATE developer_profiles SET moderation_hidden = true WHERE account_id = %s",
                (profile["account_id"],),
            )
        return report


async def release_profile_hold(db: AsyncConnection[DictRow], profile_id: UUID) -> bool:
    cursor = await db.execute(
        """UPDATE developer_profiles SET moderation_hidden = false
           WHERE account_id = %s AND moderation_hidden""",
        (profile_id,),
    )
    return cursor.rowcount == 1
