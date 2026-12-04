"""Loopback dashboard for catalog operators."""

from datetime import UTC, datetime, timedelta
from html import escape
from importlib.resources import files

import psycopg
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.database import connect, database_url
from app.public_catalog import CATALOG_RETENTION
from app.status import CatalogStatus, SourceStatus, SyncStatus, read_catalog_status

app = FastAPI(openapi_url=None)
app.add_middleware(
    TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"], www_redirect=False
)

_STYLE = files("app").joinpath("status_dashboard.css").read_text(encoding="utf-8")
_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; "
        "form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
    ),
}
_SOURCES = {"openalex": "OpenAlex", "github": "GitHub", "huggingface": "Hugging Face"}
_KINDS = {
    "research_work": "Research works",
    "repository": "Repositories",
    "model": "Models",
    "dataset": "Datasets",
    "space": "Spaces",
}


def _time(value: datetime) -> str:
    stamp = value.astimezone(UTC)
    return f'<time datetime="{stamp.isoformat()}">{stamp:%Y-%m-%d %H:%M:%S} UTC</time>'


def _age(stamp: datetime, checked_at: datetime) -> str:
    minutes = max(0, int((checked_at - stamp).total_seconds() // 60))
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    if days:
        return f"{days}d {hours}h ago"
    if hours:
        return f"{hours}h {minutes}m ago"
    return f"{minutes}m ago" if minutes else "Just now"


def _source(row: SourceStatus, checked_at: datetime) -> str:
    name = escape(_SOURCES.get(row.source, row.source))
    kind = escape(_KINDS.get(row.kind, row.kind))
    observed = row.latest_observed_at
    observation = (
        f'{_time(observed)} <span class="age">{_age(observed, checked_at)}</span>'
        if observed
        else "No observations"
    )
    return f"""
    <li class="panel source">
      <h3>{name} <span>{kind}</span></h3>
      <dl class="stats">
        <div><dt>Searchable</dt><dd>{row.searchable:,}</dd></div>
        <div><dt>Expired</dt><dd>{row.expired:,}</dd></div>
        <div><dt>Withdrawn</dt><dd>{row.withdrawn:,}</dd></div>
      </dl>
      <dl class="observed"><dt>Latest observation</dt><dd>{observation}</dd></dl>
    </li>
    """


def _sync(sync: SyncStatus | None) -> str:
    if sync is None:
        return '<p class="muted">No OpenAlex sync has run.</p>'
    return f"""
    <dl class="sync">
      <div><dt>State</dt><dd><span class="state {sync.status}">{sync.status.title()}</span></dd></div>
      <div><dt>Updated</dt><dd>{_time(sync.updated_at)}</dd></div>
      <div><dt>Pages</dt><dd>{sync.pages:,}</dd></div>
      <div><dt>Records seen</dt><dd>{sync.records_seen:,}</dd></div>
    </dl>
    """


def _snapshot(status: CatalogStatus) -> str:
    rows = "".join(_source(row, status.checked_at) for row in status.sources)
    retention = CATALOG_RETENTION // timedelta(hours=1)
    return f"""
    <p class="checked">Last checked {_time(status.checked_at)}</p>
    <section aria-labelledby="freshness">
      <h2 id="freshness">Source freshness</h2>
      <ul class="sources" role="list">{rows}</ul>
      <p class="note">GitHub and Hugging Face observations expire after {retention} hours.</p>
    </section>
    <section class="panel sync-panel" aria-labelledby="sync">
      <h2 id="sync">Latest OpenAlex sync</h2>
      {_sync(status.last_openalex_sync)}
    </section>
    """


def _page(content: str, status_code: int = 200) -> HTMLResponse:
    return HTMLResponse(
        f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Catalog status | Global AI Activity Atlas</title>
  <style>{_STYLE}</style>
</head>
<body>
  <header class="masthead"><div class="frame">Global AI Activity Atlas</div></header>
  <main class="frame">
    <div class="heading">
      <h1>Catalog status</h1>
      <form method="get" action="/"><button type="submit">Refresh</button></form>
    </div>
    {content}
  </main>
</body>
</html>""",
        status_code=status_code,
        headers=_HEADERS,
    )


@app.get("/", response_class=HTMLResponse)
async def dashboard() -> HTMLResponse:
    url = database_url()
    if not url:
        return _page(
            '<p class="panel notice">Set ATLAS_DATABASE_URL to load catalog status.</p>',
            503,
        )
    try:
        async with await connect(url) as db:
            status = await read_catalog_status(db)
    except psycopg.Error:
        return _page(
            '<p class="panel notice">Catalog status is unavailable. '
            "Check the database connection and migrations, then refresh.</p>",
            503,
        )
    return _page(_snapshot(status))
