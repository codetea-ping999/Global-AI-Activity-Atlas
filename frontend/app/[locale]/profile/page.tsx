import { notFound } from "next/navigation";
import { ProfilePage } from "../../../components/profile-page";
import { isLocale } from "../../../lib/catalog";

export const dynamic = "force-dynamic";

export default async function Page({
  params,
}: {
  params: Promise<{ locale: string }>;
}) {
  const { locale } = await params;
  if (process.env.ATLAS_PROFILES_ENABLED !== "1" || !isLocale(locale)) {
    notFound();
  }
  return <ProfilePage locale={locale} />;
}
