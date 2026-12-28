import { WorkDetailView } from "@/components/works/WorkDetail";

export default async function WorkDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <WorkDetailView workId={id} />;
}
