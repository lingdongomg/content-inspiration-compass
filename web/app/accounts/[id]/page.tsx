import { AccountProfileCard } from "@/components/accounts/AccountProfileCard";

export default async function AccountProfilePage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <AccountProfileCard accountId={id} />;
}
