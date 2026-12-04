import { createServer } from "node:http";

const paper = {
  source_id: "W200",
  title: "BERT paper",
  source_url: "https://openalex.org/W200",
  publication_date: "2020-10-02",
  source_updated_date: "2026-05-01",
  license: "cc-by",
};
const repository = {
  source_id: "4321",
  title: "atlas-example/bert",
  source_url: "https://github.com/atlas-example/bert",
  purpose: "Repository for the benchmark",
  licenses: ["MIT"],
};
const model = {
  source_id: "model:atlas-example/bert",
  title: "atlas-example/bert-model",
  source_url: "https://huggingface.co/atlas-example/bert",
  licenses: ["apache-2.0"],
};

const relatedRepository = {
  ...repository,
  source: "github",
  kind: "repository",
  relation: "complementary",
  reason: "source_link",
  review_status: "candidate",
  shared_terms: ["bert"],
  evidence: [
    {
      source_url: repository.source_url,
      observed_at: "2026-05-02T10:00:00Z",
      field: "purpose",
      value: "Implementation documented at " + paper.source_url,
    },
    {
      source_url: paper.source_url,
      observed_at: "2026-05-02T10:00:00Z",
      field: "catalog_metadata",
      value: paper.title,
    },
  ],
};

const paths = new Map([
  ["/api/v1/research/indexed/search", { items: [paper] }],
  ["/api/v1/artifacts/repository/indexed/search", { items: [repository] }],
  ["/api/v1/artifacts/model/search", { items: [model] }],
]);

const siteOrigin = "http://127.0.0.1:4381";
const profileId = "1727663b-ff64-4af0-a136-3e5e22820bc5";
const claimId = "f314f42a-ec14-4ccc-9c5b-2917ae9d56fd";
const claimsPath = "/api/v1/profiles/me/claims";
const observedAt = "2026-11-30T00:00:00Z";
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
      observed_at: observedAt,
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
      observed_at: observedAt,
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
  const query = url.searchParams.get("q");
  response.setHeader("content-type", "application/json");
  if (url.pathname === "/health") {
    return response.end("{}");
  }
  if (url.pathname === "/api/v1/catalog/visibility" && request.method === "POST") {
    let body = "";
    for await (const chunk of request) body += chunk;
    const { items } = JSON.parse(body);
    return response.end(JSON.stringify({ visible: items.map(() => true) }));
  }
  if (
    url.pathname.startsWith("/api/v1/auth/") ||
    url.pathname.startsWith("/api/v1/profiles")
  ) {
    try {
      return await handleProfiles(request, response, url);
    } catch {
      response.writeHead(400);
      return response.end("{}");
    }
  }

  if (url.pathname === "/api/v1/relations/suggestions") {
    switch (url.searchParams.get("source")) {
      case "openalex":
        if (url.searchParams.get("id") !== paper.source_id) break;
        return response.end(
          JSON.stringify({
            items: [
              relatedRepository,
              {
                ...relatedRepository,
                source_id: "4322",
                title: "Untrusted relation evidence",
                evidence: [
                  {
                    ...relatedRepository.evidence[0],
                    source_url: "https://github.com.example.org/repo",
                  },
                  relatedRepository.evidence[1],
                ],
              },
            ],
          }),
        );
      case "huggingface":
        response.writeHead(503);
        return response.end("{}");
    }
    response.writeHead(404);
    return response.end("{}");
  }
  if (
    query === "temporarily unavailable" &&
    url.pathname === "/api/v1/research/search"
  ) {
    response.writeHead(503, { "Retry-After": "30" });
    return response.end("{}");
  }
  if (
    query === "malformed link" &&
    url.pathname === "/api/v1/artifacts/repository/indexed/search"
  ) {
    return response.end(
      JSON.stringify({
        items: [
          {
            ...repository,
            title: "Unexpected destination",
            source_url: "https://github.com.example.org/repo",
          },
        ],
      }),
    );
  }
  const result = query === "bert" ? paths.get(url.pathname) : undefined;
  return response.end(JSON.stringify(result ?? { items: [] }));
}).listen(4382, "127.0.0.1");
