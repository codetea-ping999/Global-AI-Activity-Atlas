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

createServer((request, response) => {
  const url = new URL(request.url, "http://127.0.0.1:4382");
  const send = (status, body, headers = {}) => {
    response.writeHead(status, { "content-type": "application/json", ...headers });
    response.end(JSON.stringify(body));
  };
  if (url.pathname === "/health") return send(200, {});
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
