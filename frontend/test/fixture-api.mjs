import { createServer } from "node:http";

const observedAt = "2026-05-02T10:00:00Z";
const paper = {
  source: "openalex",
  source_id: "W200",
  title: "BERT paper",
  source_url: "https://openalex.org/W200",
  publication_date: "2020-10-02",
  source_updated_date: "2026-05-01",
  observed_at: observedAt,
  license: "cc-by",
};
const repository = {
  source: "github",
  kind: "repository",
  source_id: "4321",
  title: "atlas-example/bert",
  source_url: "https://github.com/atlas-example/bert",
  purpose: "Repository for the benchmark",
  licenses: ["MIT"],
  observed_at: observedAt,
};
const model = {
  source: "huggingface",
  kind: "model",
  source_id: "model:atlas-example/bert",
  title: "atlas-example/bert-model",
  source_url: "https://huggingface.co/atlas-example/bert",
  licenses: ["apache-2.0"],
  observed_at: observedAt,
};
const space = {
  source: "huggingface",
  kind: "space",
  source_id: "space:atlas-example/bert-demo",
  title: "atlas-example/bert-demo",
  source_url: "https://huggingface.co/spaces/atlas-example/bert-demo",
  observed_at: observedAt,
};

const index = new Map([
  ["/api/v1/research/indexed", paper],
  ["/api/v1/artifacts/repository/indexed", repository],
  ["/api/v1/artifacts/model/indexed", model],
  ["/api/v1/artifacts/dataset/indexed", null],
  ["/api/v1/artifacts/space/indexed", space],
]);
const freshRepository = {
  ...repository,
  purpose: "Updated benchmark implementation",
  licenses: ["BSD-3-Clause"],
  source_updated_at: "2026-05-03T17:00:00Z",
  observed_at: "2026-05-04T10:00:00Z",
};

const siteOrigin = "http://127.0.0.1:4381";
const profileId = "1727663b-ff64-4af0-a136-3e5e22820bc5";
const claimId = "f314f42a-ec14-4ccc-9c5b-2917ae9d56fd";
const claimsPath = "/api/v1/profiles/me/claims";
const profileObservedAt = "2026-11-30T00:00:00Z";
const otherProfile = {
  id: "4ba0813b-257d-414f-aa92-811989c5b38a",
  display_name: "Other Developer",
  bio: "",
  skills: [],
  interests: [],
  collaboration: "open",
  contact_url: null,
  repositories: [
    {
      title: "sample/public-work",
      url: "https://github.com/sample/public-work",
      observed_at: profileObservedAt,
    },
  ],
};
let profile = null;
let signedIn = false;
let claim = null;

async function handleProfiles(request, response, url) {
  const { method } = request;
  if (method !== "GET" && request.headers.origin !== siteOrigin) {
    response.writeHead(403);
    return response.end("{}");
  }
  if (url.pathname === "/api/v1/auth/github/start" && method === "POST") {
    response.writeHead(303, {
      location: `/api/v1/auth/github/callback?${url.searchParams}`,
      "set-cookie": "fixture_oauth=1; HttpOnly; SameSite=Lax; Path=/",
    });
    return response.end();
  }
  if (
    url.pathname === "/api/v1/auth/github/callback" &&
    request.headers.cookie?.includes("fixture_oauth=1")
  ) {
    signedIn = true;
    const locale = url.searchParams.get("locale") === "ja" ? "ja" : "en";
    response.writeHead(303, {
      location: `/${locale}/profile`,
      "set-cookie": [
        "fixture_oauth=; Max-Age=0; HttpOnly; SameSite=Lax; Path=/",
        "fixture_session=1; HttpOnly; SameSite=Lax; Path=/",
      ],
    });
    return response.end();
  }
  if (url.pathname === "/api/v1/profiles") {
    if (!profile?.is_public)
      return response.end(JSON.stringify([otherProfile]));
    const { is_public, share_github_link, ...publicFields } = profile;
    return response.end(
      JSON.stringify([
        otherProfile,
        {
          ...publicFields,
          id: profileId,
          contact_url: share_github_link
            ? "https://github.com/atlas-example"
            : null,
        },
      ]),
    );
  }
  if (!signedIn || !request.headers.cookie?.includes("fixture_session=1")) {
    response.writeHead(401);
    return response.end("{}");
  }
  if (
    url.pathname === `/api/v1/profiles/${otherProfile.id}/reports` &&
    method === "POST"
  ) {
    let body = "";
    for await (const chunk of request) body += chunk;
    response.writeHead(JSON.parse(body).reason === "impersonation" ? 202 : 422);
    return response.end();
  }
  if (url.pathname === claimsPath && method === "GET") {
    return response.end(JSON.stringify(claim ? [claim] : []));
  }
  if (url.pathname === claimsPath && method === "POST") {
    let body = "";
    for await (const chunk of request) body += chunk;
    if (!profile || JSON.parse(body).repository !== "atlas-example/atlas") {
      response.writeHead(404);
      return response.end("{}");
    }
    claim = {
      id: claimId,
      title: "atlas-example/atlas",
      url: "https://github.com/atlas-example/atlas",
      observed_at: profileObservedAt,
      status: "pending",
      eligible: true,
    };
    response.writeHead(202);
    return response.end();
  }
  if (url.pathname === `${claimsPath}/${claimId}` && method === "DELETE") {
    claim = null;
    response.writeHead(204);
    return response.end();
  }
  if (url.pathname === "/api/v1/profiles/me" && method === "PUT") {
    let body = "";
    for await (const chunk of request) body += chunk;
    profile = JSON.parse(body);
  }
  if (url.pathname === "/api/v1/auth/logout" || method === "DELETE") {
    if (method === "DELETE") {
      profile = null;
      claim = null;
    }
    signedIn = false;
    response.writeHead(204, {
      "set-cookie":
        "fixture_session=; Max-Age=0; HttpOnly; SameSite=Lax; Path=/",
    });
    return response.end();
  }
  return response.end(
    JSON.stringify({ id: profileId, profile, moderation_hidden: false }),
  );
}

createServer(async (request, response) => {
  const url = new URL(request.url, "http://127.0.0.1:4382");
  const send = (status, body, headers = {}) => {
    response.writeHead(status, { "content-type": "application/json", ...headers });
    response.end(JSON.stringify(body));
  };
  if (url.pathname === "/health") return send(200, {});
  if (
    url.pathname.startsWith("/api/v1/auth/") ||
    url.pathname.startsWith("/api/v1/profiles")
  ) {
    response.setHeader("content-type", "application/json");
    try {
      return await handleProfiles(request, response, url);
    } catch {
      response.writeHead(400);
      return response.end("{}");
    }
  }

  if (url.pathname === "/api/v1/relations/suggestions") {
    const source = url.searchParams.get("source");
    if (source === "github") return send(404, {});
    if (source === "huggingface") return send(503, {});
    return send(200, { ranking: "keyword", items: [{
      source: "github", source_id: repository.source_id, kind: "repository",
      title: repository.title, source_url: repository.source_url,
      relation: "complementary", reason: "source_link", review_status: "candidate",
      shared_terms: [], evidence: [
        { source_url: paper.source_url, observed_at: observedAt, field: "catalog_metadata", value: paper.title },
        { source_url: repository.source_url, observed_at: observedAt, field: "purpose", value: "Example implementation" },
      ],
    }] });
  }

  const root = url.pathname.replace(/\/(search|item)$/, "");
  if (request.method !== "GET" || !index.has(root)) {
    return send(404, { detail: "Not found" });
  }
  const item = index.get(root);
  if (url.pathname === root + "/item") {
    if (!item || item.source_id !== url.searchParams.get("id")) {
      return send(404, { detail: "Not found" });
    }
    return send(200, item === repository ? freshRepository : item);
  }
  if (url.pathname !== root + "/search") {
    return send(404, { detail: "Not found" });
  }

  const query = url.searchParams.get("q");
  if (
    root === "/api/v1/research/indexed" &&
    ["temporarily unavailable", "partial"].includes(query)
  ) {
    return send(503, { detail: "Unavailable" }, { "Retry-After": "30" });
  }
  if (query === "malformed link" && item === repository) {
    return send(200, {
      items: [
        {
          ...repository,
          title: "Unexpected destination",
          source_url: "https://github.com.example.org/repo",
        },
      ],
    });
  }
  const indexedMatch =
    query === "bert" ||
    (query === "RAG" && item === repository) ||
    (query === "partial" && item === model);
  return send(200, { items: indexedMatch && item ? [item] : [] });
}).listen(4382, "127.0.0.1");
