"""Opt-in directory, owner-only settings and GitHub sign-in."""

import asyncio
import secrets
from collections.abc import AsyncIterator
from typing import Annotated, Literal
from uuid import UUID

import httpx
import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.routing import APIRoute
from psycopg import AsyncConnection
from psycopg.rows import DictRow
from pydantic import BaseModel, ConfigDict, Field

from app.connectors.github import valid_repository_name
from app.database import connect, database_url
from app.profile_auth import (
    TOKEN,
    GitHubIdentity,
    OAuthUnavailable,
    ProfileOAuth,
    oauth_settings,
)
from app.profile_claims import RepositoryClaim, own_claims, submit_claim, withdraw_claim
from app.profile_moderation import ReportReason, submit_report
from app.profile_store import (
    CHALLENGE_AGE,
    SESSION_AGE,
    ProfileInput,
    ProfileSettings,
    PublicProfile,
    consume_challenge,
    delete_account,
    issue_challenge,
    logout,
    own_profile,
    public_profile,
    public_profiles,
    save_profile,
    session_account,
    start_session,
)

_BROWSER = "__Host-atlas_oauth"
_SESSION = "__Host-atlas_session"
_PRIVATE = {"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"}
_COOKIE = {"secure": True, "httponly": True, "samesite": "lax", "path": "/"}


def _error(status: int, detail: str, **extra: str) -> HTTPException:
    return HTTPException(status, detail, headers={**_PRIVATE, **extra})


class PrivateRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def private(request: Request) -> Response:
            try:
                reply = await handle(request)
            except RequestValidationError:
                raise _error(422, "Profile request is invalid") from None
            reply.headers.update(_PRIVATE)
            return reply

        return private


router = APIRouter(prefix="/api/v1", tags=["profiles"], route_class=PrivateRoute)


def configuration() -> ProfileOAuth:
    settings = oauth_settings()
    if settings is None:
        raise _error(404, "Profiles are unavailable")
    return settings


Config = Annotated[ProfileOAuth, Depends(configuration)]


async def profile_db(_settings: Config) -> AsyncIterator[AsyncConnection[DictRow]]:
    url = database_url()
    if not url:
        raise _error(503, "Profile storage is unavailable")
    try:
        async with await connect(url) as db:
            yield db
    except psycopg.Error as exc:
        raise _error(503, "Profile storage is unavailable") from exc


Database = Annotated[AsyncConnection[DictRow], Depends(profile_db)]


async def github_identity() -> AsyncIterator[GitHubIdentity]:
    async with httpx.AsyncClient(
        timeout=5,
        follow_redirects=False,
        trust_env=False,
        headers={"User-Agent": "Global-AI-Activity-Atlas/0.1"},
    ) as client:
        yield GitHubIdentity(client)


Identity = Annotated[GitHubIdentity, Depends(github_identity)]


def _cookie(request: Request, name: str) -> str | None:
    value = request.cookies.get(name)
    return value if value and TOKEN.fullmatch(value) else None


def check_origin(request: Request, settings: Config) -> None:
    if request.headers.getlist("origin") != [settings.origin]:
        raise _error(403, "Request origin is not allowed")


async def owner(request: Request, db: Database) -> UUID:
    token = _cookie(request, _SESSION)
    account = await session_account(db, token) if token else None
    if account is None:
        raise _error(401, "Sign in to manage your profile")
    return account


Owner = Annotated[UUID, Depends(owner)]


@router.post("/auth/github/start", dependencies=[Depends(check_origin)])
async def start(
    request: Request,
    settings: Config,
    db: Database,
    locale: Literal["en", "ja"] = "en",
) -> RedirectResponse:
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    browser = _cookie(request, _BROWSER) or secrets.token_urlsafe(32)
    if not await issue_challenge(db, state, browser, verifier, locale):
        raise _error(429, "Sign-in is busy. Try again soon.", **{"Retry-After": "30"})
    reply = RedirectResponse(settings.authorize(state, verifier), 303, headers=_PRIVATE)
    reply.set_cookie(
        _BROWSER, browser, max_age=int(CHALLENGE_AGE.total_seconds()), **_COOKIE
    )
    return reply


def _cancelled_auth(status: int, detail: str) -> JSONResponse:
    reply = JSONResponse({"detail": detail}, status_code=status, headers=_PRIVATE)
    reply.delete_cookie(_BROWSER, **_COOKIE)
    return reply


@router.get("/auth/github/callback")
async def callback(
    request: Request,
    settings: Config,
    db: Database,
    identity: Identity,
    code: Annotated[str | None, Query(max_length=512)] = None,
    state: Annotated[str | None, Query(max_length=43)] = None,
) -> Response:
    browser = _cookie(request, _BROWSER)
    challenge = (
        await consume_challenge(db, state, browser)
        if browser and state and TOKEN.fullmatch(state)
        else None
    )
    if (
        challenge is None
        or not code
        or any(not 33 <= ord(char) <= 126 for char in code)
    ):
        return _cancelled_auth(400, "Sign-in could not be completed. Start again.")
    verifier, locale = challenge
    try:
        async with asyncio.timeout(10):
            github_id, login = await identity.identify(settings, code, verifier)
    except (OAuthUnavailable, TimeoutError):
        return _cancelled_auth(502, "GitHub sign-in is temporarily unavailable")
    token = secrets.token_urlsafe(32)
    await start_session(db, github_id, login, token, _cookie(request, _SESSION))
    reply = RedirectResponse(f"/{locale}/profile", 303, headers=_PRIVATE)
    reply.delete_cookie(_BROWSER, **_COOKIE)
    reply.set_cookie(
        _SESSION, token, max_age=int(SESSION_AGE.total_seconds()), **_COOKIE
    )
    return reply


@router.post("/auth/logout", status_code=204, dependencies=[Depends(check_origin)])
async def end(request: Request, db: Database) -> Response:
    token = _cookie(request, _SESSION)
    if token:
        await logout(db, token)
    reply = Response(status_code=204, headers=_PRIVATE)
    reply.delete_cookie(_SESSION, **_COOKIE)
    return reply


@router.get("/profiles/me")
async def read_own(db: Database, account: Owner) -> ProfileSettings:
    return await own_profile(db, account)


@router.put("/profiles/me", dependencies=[Depends(check_origin)])
async def update_own(
    values: ProfileInput, db: Database, account: Owner
) -> ProfileSettings:
    hidden = await save_profile(db, account, values)
    if hidden is None:
        raise _error(429, "Wait before publishing again", **{"Retry-After": "2"})
    return ProfileSettings(id=account, profile=values, moderation_hidden=hidden)


@router.delete("/profiles/me", status_code=204, dependencies=[Depends(check_origin)])
async def remove_own(db: Database, account: Owner) -> Response:
    await delete_account(db, account)
    reply = Response(status_code=204, headers=_PRIVATE)
    reply.delete_cookie(_SESSION, **_COOKIE)
    return reply


class RepositoryClaimInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    repository: Annotated[str, Field(max_length=140)]


@router.get("/profiles/me/claims")
async def read_own_claims(db: Database, account: Owner) -> list[RepositoryClaim]:
    return await own_claims(db, account)


@router.post(
    "/profiles/me/claims", status_code=202, dependencies=[Depends(check_origin)]
)
async def claim_repository(
    values: RepositoryClaimInput, db: Database, account: Owner
) -> Response:
    if not valid_repository_name(values.repository):
        raise _error(422, "Use a GitHub owner/repository name")
    outcome = await submit_claim(db, account, values.repository)
    if outcome == "missing":
        raise _error(404, "No current ownership evidence in the public GitHub index")
    if outcome == "profile_required":
        raise _error(409, "Save a profile before submitting a claim")
    if outcome == "limit":
        raise _error(409, "Remove an existing claim before submitting another")
    return Response(status_code=202)


@router.delete(
    "/profiles/me/claims/{claim_id}",
    status_code=204,
    dependencies=[Depends(check_origin)],
)
async def remove_claim(claim_id: UUID, db: Database, account: Owner) -> Response:
    if not await withdraw_claim(db, account, claim_id):
        raise _error(404, "Claim not found")
    return Response(status_code=204)


@router.get("/profiles")
async def directory(
    db: Database, limit: Annotated[int, Query(ge=1, le=50)] = 20
) -> list[PublicProfile]:
    return await public_profiles(db, limit)


@router.get("/profiles/{profile_id}")
async def read_public(profile_id: UUID, db: Database) -> PublicProfile:
    profile = await public_profile(db, profile_id)
    if profile is None:
        raise _error(404, "Profile not found")
    return profile


class ProfileReportInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: ReportReason


@router.post(
    "/profiles/{profile_id}/reports",
    status_code=202,
    dependencies=[Depends(check_origin)],
)
async def report_profile(
    profile_id: UUID, values: ProfileReportInput, db: Database, account: Owner
) -> Response:
    outcome = await submit_report(db, account, profile_id, values.reason)
    if outcome == "missing":
        raise _error(404, "Profile not found")
    if outcome == "throttled":
        raise _error(429, "Daily report limit reached", **{"Retry-After": "86400"})
    return Response(status_code=202)
