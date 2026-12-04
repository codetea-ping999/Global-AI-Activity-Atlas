"""Verify privacy, same-origin writes and one-time OAuth against PostgreSQL."""

import asyncio
import base64
import io
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
from psycopg import sql
from psycopg.conninfo import make_conninfo

from app.cli import main as atlas
from app.connectors.http import MetadataHTTP, RequestBudget
from app.database import connect, migrate
from app.main import app
from app.profile_auth import GitHubIdentity
from app.profile_store import digest, purge_expired_profile_state
from app.profiles import github_identity
from app.public_catalog import refresh_public_catalog

_TEST_URL = os.environ.get("ATLAS_TEST_DATABASE_URL")
_ORIGIN = "https://atlas.test"
_BROWSER = "__Host-atlas_oauth"
_SESSION = "__Host-atlas_session"
_START = "/api/v1/auth/github/start"
_CALLBACK = "/api/v1/auth/github/callback"
_PROFILES = "/api/v1/profiles"


class ProfileConfigurationTests(unittest.IsolatedAsyncioTestCase):
    async def test_directory_and_login_are_disabled_without_explicit_opt_in(
        self,
    ) -> None:
        with patch.dict(os.environ, {}, clear=True):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url=_ORIGIN
            ) as client:
                responses = [
                    await client.get(_PROFILES),
                    await client.post(_START, headers={"Origin": _ORIGIN}),
                ]
        for response in responses:
            self.assertEqual(response.status_code, 404)
            self.assertEqual(response.headers["Cache-Control"], "private, no-store")
            self.assertNotIn("Set-Cookie", response.headers)


@unittest.skipUnless(
    _TEST_URL, "set ATLAS_TEST_DATABASE_URL to a disposable PostgreSQL database"
)
class ProfileTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        assert _TEST_URL
        schema = f"atlas_profiles_{uuid4().hex}"
        identifier = sql.Identifier(schema)
        admin = await connect(_TEST_URL)
        self.addAsyncCleanup(admin.close)
        await admin.execute(sql.SQL("CREATE SCHEMA {}").format(identifier))
        self.addAsyncCleanup(
            admin.execute, sql.SQL("DROP SCHEMA {} CASCADE").format(identifier)
        )
        url = make_conninfo(_TEST_URL, options=f"-c search_path={schema}")
        self.db = await connect(url)
        self.addAsyncCleanup(self.db.close)
        await migrate(self.db)
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "ATLAS_DATABASE_URL": url,
                    "ATLAS_PROFILES_ENABLED": "1",
                    "ATLAS_PROFILE_ORIGIN": _ORIGIN,
                    "ATLAS_GITHUB_OAUTH_CLIENT_ID": "fixture-client",
                    "ATLAS_GITHUB_OAUTH_CLIENT_SECRET": "fixture-secret",
                },
            )
        )
        self.requests = []
        upstream = await self.enterAsyncContext(
            httpx.AsyncClient(
                transport=httpx.MockTransport(self._github), follow_redirects=False
            )
        )

        async def identity() -> GitHubIdentity:
            return GitHubIdentity(upstream)

        self.enterContext(
            patch.dict(app.dependency_overrides, {github_identity: identity})
        )

    def _github(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url == "https://github.com/login/oauth/access_token":
            fields = parse_qs(request.content.decode())
            code = fields["code"][0]
            return httpx.Response(
                200,
                json={
                    "access_token": f"fixture-{code}",
                    "token_type": "bearer",
                    "scope": "repo" if code == "excess-scope" else "",
                },
            )
        self.assertEqual(str(request.url), "https://api.github.com/user")
        token = request.headers["Authorization"]
        return httpx.Response(
            200,
            json={
                "id": 101 if token.endswith("alice") else 102,
                "login": "fixture-alice" if token.endswith("alice") else "fixture-bob",
                "email": "excluded@example.test",
            },
        )

    async def _browser(self) -> httpx.AsyncClient:
        return await self.enterAsyncContext(
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url=_ORIGIN,
                follow_redirects=False,
            )
        )

    async def _begin(self, client: httpx.AsyncClient) -> dict[str, list[str]]:
        response = await client.post(
            _START, headers={"Origin": _ORIGIN}, params={"locale": "ja"}
        )
        self.assertEqual(response.status_code, 303, response.text)
        self.assertIn("HttpOnly", response.headers["Set-Cookie"])
        self.assertIn("Secure", response.headers["Set-Cookie"])
        target = urlsplit(response.headers["Location"])
        self.assertEqual(target.netloc, "github.com")
        params = parse_qs(target.query, keep_blank_values=True)
        self.assertEqual(params["scope"], [""])
        self.assertEqual(params["code_challenge_method"], ["S256"])
        self.assertEqual(params["redirect_uri"], [_ORIGIN + _CALLBACK])
        return params

    async def _sign_in(self, client: httpx.AsyncClient, code: str) -> str:
        params = await self._begin(client)
        response = await client.get(
            _CALLBACK, params={"code": code, "state": params["state"][0]}
        )
        self.assertEqual(response.status_code, 303, response.text)
        self.assertEqual(response.headers["Location"], "/ja/profile")
        self.assertIn(_SESSION, client.cookies)
        exchange = parse_qs(self.requests[-2].content.decode())
        challenge = (
            base64.urlsafe_b64encode(digest(exchange["code_verifier"][0]))
            .decode()
            .rstrip("=")
        )
        self.assertEqual(params["code_challenge"], [challenge])
        profile = await client.get(_PROFILES + "/me")
        self.assertEqual(profile.status_code, 200, profile.text)
        return profile.json()["id"]

    async def test_private_publish_and_withdraw_with_owned_session_only(self) -> None:
        alice, bob, visitor = [await self._browser() for _ in range(3)]
        alice_id = await self._sign_in(alice, "alice")
        await self._sign_in(bob, "bob")
        data = {
            "display_name": "アトラス",
            "bio": "Private draft",
            "skills": ["Python"],
        }
        origin = {"Origin": _ORIGIN}
        self.assertEqual(
            (
                await visitor.put(_PROFILES + "/me", json=data, headers=origin)
            ).status_code,
            401,
        )
        blocked = await alice.put(
            _PROFILES + "/me", json=data, headers={"Origin": "https://other.test"}
        )
        self.assertEqual(blocked.status_code, 403)
        saved = await alice.put(_PROFILES + "/me", json=data, headers=origin)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertFalse(saved.json()["profile"]["is_public"])
        self.assertIn("no-store", saved.headers["Cache-Control"])
        self.assertEqual((await bob.get(_PROFILES + "/me")).json()["profile"], None)
        self.assertEqual((await bob.get(f"{_PROFILES}/{alice_id}")).status_code, 404)
        self.assertEqual((await visitor.get(_PROFILES)).json(), [])

        invalid = await bob.put(
            _PROFILES + "/me", json={**data, "account_id": alice_id}, headers=origin
        )
        self.assertEqual(invalid.status_code, 422)
        self.assertNotIn("Private draft", invalid.text)
        await self.db.execute(
            "UPDATE developer_profiles SET updated_at = now() - interval '1 minute'"
        )
        data.update(is_public=True, share_github_link=True, collaboration="open")
        self.assertEqual(
            (await alice.put(_PROFILES + "/me", json=data, headers=origin)).status_code,
            200,
        )
        public = (await visitor.get(f"{_PROFILES}/{alice_id}")).json()
        self.assertEqual(public["contact_url"], "https://github.com/fixture-alice")
        self.assertNotIn("github_id", public)
        self.assertNotIn("email", public)
        rate = await alice.put(_PROFILES + "/me", json=data, headers=origin)
        self.assertEqual(rate.status_code, 429)
        data["is_public"] = False
        self.assertEqual(
            (await alice.put(_PROFILES + "/me", json=data, headers=origin)).status_code,
            200,
        )
        self.assertEqual(
            (await visitor.get(f"{_PROFILES}/{alice_id}")).status_code, 404
        )

    async def test_challenge_is_browser_bound_single_use_and_rejects_extra_scopes(
        self,
    ) -> None:
        owner, other = await self._browser(), await self._browser()
        params = await self._begin(owner)
        callback = {"state": params["state"][0], "code": "alice"}
        self.assertEqual((await other.get(_CALLBACK, params=callback)).status_code, 400)
        cookie = owner.cookies[_BROWSER]
        self.assertEqual((await owner.get(_CALLBACK, params=callback)).status_code, 303)
        other.cookies.set(_BROWSER, cookie)
        self.assertEqual((await other.get(_CALLBACK, params=callback)).status_code, 400)
        self.assertEqual(len(self.requests), 2)
        excess = await self._begin(other)
        denied = await other.get(
            _CALLBACK,
            params={
                "state": excess["state"][0],
                "code": "excess-scope",
            },
        )
        self.assertEqual(denied.status_code, 502)
        self.assertNotIn(_SESSION, other.cookies)
        self.assertEqual(
            len(self.requests), 3
        )  # The broader token never reaches /user.

    async def test_reports_are_bounded_and_moderation_survives_owner_updates(
        self,
    ) -> None:
        alice, bob, visitor = [await self._browser() for _ in range(3)]
        target = await self._sign_in(alice, "alice")
        await self._sign_in(bob, "bob")
        origin = {"Origin": _ORIGIN}
        profile_url = f"{_PROFILES}/{target}"
        report_url = profile_url + "/reports"
        report = {"reason": "impersonation"}
        values = {"display_name": "Public draft", "is_public": True}
        self.assertEqual(
            (await bob.post(report_url, headers=origin, json=report)).status_code, 404
        )
        self.assertEqual(
            (
                await alice.put(_PROFILES + "/me", headers=origin, json=values)
            ).status_code,
            200,
        )
        for client, status in ((visitor, 401), (alice, 404)):
            self.assertEqual(
                (
                    await client.post(report_url, headers=origin, json=report)
                ).status_code,
                status,
            )
        self.assertEqual((await bob.post(report_url, json=report)).status_code, 403)
        self.assertEqual(
            (
                await bob.post(
                    report_url, headers=origin, json={**report, "text": "extra"}
                )
            ).status_code,
            422,
        )
        submitted = await asyncio.gather(
            *(bob.post(report_url, headers=origin, json=report) for _ in range(4))
        )
        self.assertEqual([reply.status_code for reply in submitted], [202] * 4)
        queue = await self._cli("profile-reports")
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]["profile_id"], target)
        self.assertEqual(queue[0]["reason"], "impersonation")
        self.assertNotIn("reporter_id", queue[0])

        rows = await self.db.execute(
            """WITH fixtures AS (
                   INSERT INTO profile_accounts (github_id, github_login)
                   SELECT n, 'fixture-' || n FROM generate_series(200, 204) AS t(n) RETURNING id
               )
               INSERT INTO developer_profiles (account_id, display_name, bio, skills,
                                               interests, collaboration, is_public)
               SELECT id, 'Fixture', '', '{}', '{}', 'unavailable', true FROM fixtures
               RETURNING account_id"""
        )
        more = await asyncio.gather(
            *(
                bob.post(
                    f"{_PROFILES}/{row['account_id']}/reports",
                    headers=origin,
                    json=report,
                )
                for row in await rows.fetchall()
            )
        )
        self.assertEqual(sorted(reply.status_code for reply in more), [202] * 4 + [429])

        result = await self._cli(
            "review-profile-report", queue[0]["id"], "--decision", "hide"
        )
        self.assertEqual(result["decision"], "hide")
        self.assertEqual((await visitor.get(profile_url)).status_code, 404)
        self.assertNotIn(
            target, [item["id"] for item in (await visitor.get(_PROFILES)).json()]
        )
        self.assertTrue(
            (await alice.get(_PROFILES + "/me")).json()["moderation_hidden"]
        )
        await self.db.execute(
            "UPDATE developer_profiles SET updated_at = now() - interval '1 minute'"
        )
        saved = await alice.put(_PROFILES + "/me", headers=origin, json=values)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertTrue(saved.json()["moderation_hidden"])
        self.assertEqual((await visitor.get(profile_url)).status_code, 404)

        await self._cli("restore-profile", target)
        self.assertEqual((await visitor.get(profile_url)).status_code, 200)
        pending = await self._cli("profile-reports")
        self.assertEqual(len(pending), 4)
        dismissed = await self._cli(
            "review-profile-report", pending[0]["id"], "--decision", "dismiss"
        )
        self.assertEqual(dismissed["decision"], "dismiss")
        await self.db.execute(
            "UPDATE profile_reports SET created_at = now() - interval '31 days'"
        )
        self.assertEqual((await purge_expired_profile_state(self.db))["reports"], 5)
        self.assertEqual(await self._cli("profile-reports"), [])

    async def test_repository_claim_requires_review_and_current_ownership(self) -> None:
        alice, bob, visitor = [await self._browser() for _ in range(3)]
        profile_id = await self._sign_in(alice, "alice")
        await self._sign_in(bob, "bob")
        origin = {"Origin": _ORIGIN}
        claim_path = _PROFILES + "/me/claims"
        settings_path = _PROFILES + "/me"
        public_path = f"{_PROFILES}/{profile_id}"
        claim = {"repository": "Fixture-Alice/Atlas"}

        async def index_repository(owner_id: int, full_name: str) -> None:
            async with httpx.AsyncClient(
                base_url="https://api.github.com",
                transport=httpx.MockTransport(
                    lambda _: httpx.Response(
                        200,
                        json={
                            "items": [
                                {
                                    "id": 73,
                                    "full_name": full_name,
                                    "private": False,
                                    "owner": {"id": owner_id},
                                }
                            ]
                        },
                    )
                ),
            ) as provider:
                result = await refresh_public_catalog(
                    self.db,
                    MetadataHTTP(provider, RequestBudget()),
                    "repository",
                    "atlas",
                    5,
                )
            self.assertEqual(result.indexed, 1)

        await index_repository(101, "fixture-alice/atlas")
        self.assertEqual(
            (await alice.post(claim_path, headers=origin, json=claim)).status_code, 409
        )
        for owner in (alice, bob):
            saved = await owner.put(
                settings_path, headers=origin, json={"display_name": "Fixture"}
            )
            self.assertEqual(saved.status_code, 200)
        self.assertEqual((await visitor.get(claim_path)).status_code, 401)
        self.assertEqual((await alice.post(claim_path, json=claim)).status_code, 403)
        self.assertEqual(
            (
                await alice.post(
                    claim_path,
                    headers=origin,
                    json={"repository": "https://github.com/fixture-alice/atlas"},
                )
            ).status_code,
            422,
        )
        self.assertEqual(
            (await bob.post(claim_path, headers=origin, json=claim)).status_code, 404
        )
        for _ in range(2):
            self.assertEqual(
                (await alice.post(claim_path, headers=origin, json=claim)).status_code,
                202,
            )
        [pending] = (await alice.get(claim_path)).json()
        self.assertEqual(pending["status"], "pending")
        self.assertEqual((await bob.get(claim_path)).json(), [])
        claim_id = pending["id"]
        self.assertEqual(
            (await bob.delete(f"{claim_path}/{claim_id}", headers=origin)).status_code,
            404,
        )
        await self.db.execute(
            "UPDATE developer_profiles SET updated_at = now() - interval '1 minute'"
        )
        saved = await alice.put(
            settings_path,
            headers=origin,
            json={"display_name": "Alice", "is_public": True},
        )
        self.assertEqual(saved.status_code, 200)
        self.assertEqual((await visitor.get(public_path)).json()["repositories"], [])

        await index_repository(102, "fixture-bob/atlas")
        [queued] = await self._cli("profile-claims")
        self.assertFalse(queued["ownership_matches"])
        self.assertNotIn("github_id", queued)
        self.assertIsNone(
            await self._cli(
                "review-profile-claim", claim_id, "--decision", "approved", status=1
            )
        )

        await index_repository(101, "fixture-alice/atlas")
        reviewed = await self._cli(
            "review-profile-claim", claim_id, "--decision", "approved"
        )
        self.assertEqual(reviewed["status"], "approved")
        public_profile = (await visitor.get(public_path)).json()
        self.assertIsNone(public_profile["contact_url"])
        [link] = public_profile["repositories"]
        self.assertEqual(link["url"], "https://github.com/fixture-alice/atlas")
        self.assertTrue(link["observed_at"])
        self.assertNotIn("github_owner_id", link)
        self.assertEqual(
            (await visitor.get(_PROFILES)).json()[0]["repositories"], [link]
        )

        await index_repository(102, "fixture-bob/atlas")
        self.assertEqual((await visitor.get(public_path)).json()["repositories"], [])
        await index_repository(101, "fixture-alice/atlas")
        await self.db.execute(
            "UPDATE artifacts SET observed_at = now() - interval '73 hours'"
        )
        self.assertEqual((await visitor.get(public_path)).json()["repositories"], [])
        await index_repository(101, "fixture-alice/atlas")
        self.assertEqual(
            (
                await alice.delete(f"{claim_path}/{claim_id}", headers=origin)
            ).status_code,
            204,
        )
        self.assertEqual((await visitor.get(public_path)).json()["repositories"], [])
        self.assertEqual((await alice.get(claim_path)).json(), [])

    async def _cli(self, *args: str, status: int = 0):
        output = io.StringIO()
        error = io.StringIO()
        with (
            patch("sys.argv", ["atlas", *args]),
            redirect_stdout(output),
            redirect_stderr(error),
        ):
            self.assertEqual(await asyncio.to_thread(atlas), status)
        return json.loads(output.getvalue()) if status == 0 else None

    async def test_account_deletion_revokes_all_sessions_and_purge_removes_expired(
        self,
    ) -> None:
        client, second = await self._browser(), await self._browser()
        account = await self._sign_in(client, "alice")
        self.assertEqual(await self._sign_in(second, "alice"), account)
        origin = {"Origin": _ORIGIN}
        saved = await client.put(
            _PROFILES + "/me", json={"display_name": "Alice"}, headers=origin
        )
        self.assertEqual(saved.status_code, 200)
        result = await client.delete(_PROFILES + "/me", headers=origin)
        self.assertEqual(result.status_code, 204)
        self.assertNotIn(_SESSION, client.cookies)
        self.assertEqual((await second.get(_PROFILES + "/me")).status_code, 401)
        self.assertIsNone(
            await (
                await self.db.execute(
                    "SELECT id FROM profile_accounts WHERE id = %s", (account,)
                )
            ).fetchone()
        )

        await self._sign_in(client, "bob")
        await self._begin(second)
        for table in ("profile_sessions", "profile_oauth_challenges"):
            await self.db.execute(
                sql.SQL(
                    "UPDATE {} SET expires_at = now() - interval '1 second'"
                ).format(sql.Identifier(table))
            )
        self.assertEqual((await client.get(_PROFILES + "/me")).status_code, 401)
        self.assertEqual(
            await purge_expired_profile_state(self.db),
            {"sessions": 1, "challenges": 1, "reports": 0},
        )
