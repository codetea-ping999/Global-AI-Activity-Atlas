import { type Scope, isKind } from "../../../lib/catalog";
import { discover } from "../../../lib/discovery";

export async function GET(request: Request) {
  const params = new URL(request.url).searchParams;
  const query = (params.get("q") ?? "").trim();
  const scope = params.get("kind") ?? "all";
  if (
    query.length < 2 ||
    query.length > 200 ||
    /[\u0000-\u001f\u007f]/u.test(query) ||
    (scope !== "all" && !isKind(scope))
  ) {
    return Response.json(
      { detail: "Invalid search parameters" },
      { status: 422 },
    );
  }
  return Response.json(await discover(query, scope as Scope), {
    headers: { "Cache-Control": "no-store" },
  });
}
