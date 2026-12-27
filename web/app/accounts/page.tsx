import { AccountStatusNotice } from "@/components/ui/AccountStatusNotice";
import { ModulePlaceholder } from "@/components/ui/ModulePlaceholder";

export default function AccountsPage() {
  return (
    <ModulePlaceholder navKey="accounts">
      <section className="panel p-6">
        <h3 className="text-sm font-semibold text-ink">账号采集状态提示（T1-F4 规范预览）</h3>
        <p className="mt-1.5 max-w-3xl text-[13px] leading-6 text-ink-2">
          账号登录态失效或触发风控时，状态会变为 login_required，并取消该账号的排队任务（不影响其他账号）；在采集器控制台重新导入登录态 Cookie 后，可调用恢复接口继续采集。
        </p>
        <div className="mt-4 max-w-3xl space-y-3">
          <AccountStatusNotice status="login_required" onResumeHref="/accounts" />
        </div>
      </section>
    </ModulePlaceholder>
  );
}
