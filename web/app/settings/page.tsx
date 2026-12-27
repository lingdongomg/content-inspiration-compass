import { EvidenceDisclosure } from "@/components/ui/EvidenceDisclosure";
import { ModulePlaceholder } from "@/components/ui/ModulePlaceholder";
import { SourceBadge, type SourceType } from "@/components/ui/SourceBadge";

const SOURCE_TYPES: SourceType[] = ["work", "comment", "hot_item", "hot_word", "manual"];

export default function SettingsPage() {
  return (
    <ModulePlaceholder navKey="settings">
      <section className="panel p-6">
        <h3 className="text-sm font-semibold text-ink">组件规范预览：来源徽标与「查看依据」</h3>
        <p className="mt-1.5 max-w-3xl text-[13px] leading-6 text-ink-2">
          所有 AI 结论、灵感卡、拆解报告与评论问答都必须展示来源类型，并可展开查看原文依据；没有原文依据时不得输出结论。
        </p>

        <div className="mt-4 flex flex-wrap items-center gap-2">
          {SOURCE_TYPES.map((type) => (
            <SourceBadge key={type} type={type} />
          ))}
        </div>

        <div className="mt-5 max-w-2xl space-y-2">
          <div className="flex flex-wrap items-center gap-2 text-[13px] text-ink-2">
            <SourceBadge type="comment" />
            <span>示例：用户在评论区追问「小户型收纳清单能不能出一期」</span>
          </div>
          <EvidenceDisclosure count={1}>
            <p className="text-ink">「求一个 10 平米卧室的收纳清单，最好带链接！」</p>
            <p className="text-xs text-ink-3">评论 · 点赞 1,286 · 2026-12-26 · 聚类标注为「需求」</p>
          </EvidenceDisclosure>
        </div>
      </section>
    </ModulePlaceholder>
  );
}
