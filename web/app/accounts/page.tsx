import { AccountOnboarding } from "@/components/accounts/AccountOnboarding";
import { AccountPool } from "@/components/accounts/AccountPool";

export default function AccountsPage() {
  return (
    <div className="flex flex-col gap-5">
      <AccountPool />
      <AccountOnboarding />
    </div>
  );
}
