"""GitHub OAuth configuration and a fixed-origin identity exchange."""

import base64
import os
import re
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit

import httpx

from app.profile_store import digest

CALLBACK_PATH = "/api/v1/auth/github/callback"
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
_LOGIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}")
_MAX_JSON = 64 * 1024


@dataclass(frozen=True)
class ProfileOAuth:
    origin: str
    client_id: str
    client_secret: str

    @property
    def redirect_uri(self) -> str:
        return self.origin + CALLBACK_PATH

    def authorize(self, state: str, verifier: str) -> str:
        challenge = (
            base64.urlsafe_b64encode(digest(verifier)).decode("ascii").rstrip("=")
        )
        return "https://github.com/login/oauth/authorize?" + urlencode(
            {
                "client_id": self.client_id,
                "redirect_uri": self.redirect_uri,
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "scope": "",
            }
        )


def _credential(value: str) -> bool:
    return 0 < len(value) <= 512 and all(33 <= ord(char) <= 126 for char in value)


def oauth_settings() -> ProfileOAuth | None:
    if os.environ.get("ATLAS_PROFILES_ENABLED") != "1":
        return None
    origin = os.environ.get("ATLAS_PROFILE_ORIGIN", "").rstrip("/")
    client_id = os.environ.get("ATLAS_GITHUB_OAUTH_CLIENT_ID", "")
    client_secret = os.environ.get("ATLAS_GITHUB_OAUTH_CLIENT_SECRET", "")
    try:
        url = urlsplit(origin)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.port == 0
            or url.username is not None
            or url.password is not None
            or url.path
            or url.query
            or url.fragment
            or re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]+)?", origin) is None
        ):
            return None
    except ValueError:
        return None
    if not _credential(client_id) or not _credential(client_secret):
        return None
    host = url.hostname
    assert host is not None
    if url.port is not None and url.port != 443:
        host = f"{host}:{url.port}"
    return ProfileOAuth(f"https://{host}", client_id, client_secret)


class OAuthUnavailable(Exception):
    """The configured identity provider failed to establish an identity."""


def _payload(response: httpx.Response) -> dict:
    response.raise_for_status()
    if len(response.content) > _MAX_JSON:
        raise OAuthUnavailable
    result = response.json()
    if not isinstance(result, dict):
        raise OAuthUnavailable
    return result


class GitHubIdentity:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def identify(
        self, config: ProfileOAuth, code: str, verifier: str
    ) -> tuple[int, str]:
        try:
            response = await self.client.post(
                "https://github.com/login/oauth/access_token",
                data={
                    "client_id": config.client_id,
                    "client_secret": config.client_secret,
                    "code": code,
                    "redirect_uri": config.redirect_uri,
                    "code_verifier": verifier,
                },
                headers={"Accept": "application/json"},
            )
            token_response = _payload(response)
            token = token_response.get("access_token")
            # A dedicated app only needs public account identity. Reject a
            # grant carrying previously authorized extra scopes.
            if (
                not isinstance(token, str)
                or not _credential(token)
                or token_response.get("scope") != ""
                or token_response.get("token_type") != "bearer"
            ):
                raise OAuthUnavailable
            response = await self.client.get(
                "https://api.github.com/user",
                headers={
                    "Accept": "application/vnd.github+json",
                    "Authorization": f"Bearer {token}",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
            )
            account = _payload(response)
        except (httpx.HTTPError, ValueError) as exc:
            raise OAuthUnavailable from exc
        github_id, login = account.get("id"), account.get("login")
        if type(github_id) is not int or not 0 < github_id < 2**63:
            raise OAuthUnavailable
        if not isinstance(login, str) or not _LOGIN.fullmatch(login):
            raise OAuthUnavailable
        return github_id, login
