import { isCatalogRef } from "../../../../lib/catalog";
import { resolveCatalogItem } from "../../../../lib/discovery";

const noStore = { "Cache-Control": "no-store" };

export async function GET(request: Request) {
  const params = new URL(request.url).searchParams;
  const ref = { kind: params.get("kind"), id: params.get("id") };
  if (!isCatalogRef(ref)) {
    return Response.json({ detail: "Invalid catalog identity" }, { status: 422, headers: noStore });
  }
  try {
    const item = await resolveCatalogItem(ref);
    return item
      ? Response.json(item, { headers: noStore })
      : Response.json({ detail: "Item not found" }, { status: 404, headers: noStore });
  } catch {
    return Response.json(
      { detail: "Catalog unavailable" }, { status: 503, headers: noStore },
    );
  }
}
