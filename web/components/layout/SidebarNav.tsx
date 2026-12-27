"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import clsx from "clsx";
import { Icon } from "@/components/icons";
import { NAV_SECTIONS } from "@/lib/navigation";

export function SidebarNav() {
  const pathname = usePathname();

  return (
    <nav aria-label="主导航" className="flex-1 overflow-y-auto px-3 pb-4">
      {NAV_SECTIONS.map((section) => (
        <div key={section.title} className="mt-5 first:mt-2">
          <p className="px-3 text-[11px] font-medium uppercase tracking-[0.14em] text-sidebar-muted">
            {section.title}
          </p>
          <ul className="mt-1.5 space-y-0.5">
            {section.items.map((item) => {
              const active =
                item.href === "/"
                  ? pathname === "/"
                  : pathname === item.href || pathname.startsWith(`${item.href}/`);
              return (
                <li key={item.key}>
                  <Link
                    href={item.href}
                    aria-current={active ? "page" : undefined}
                    className={clsx(
                      "group flex items-center gap-2.5 rounded-lg px-3 py-2 text-[13px] transition-colors",
                      active
                        ? "bg-sidebar-active font-medium text-white"
                        : "text-sidebar-text hover:bg-sidebar-hover hover:text-white",
                    )}
                  >
                    <Icon name={item.icon} className="h-[17px] w-[17px] shrink-0" />
                    <span className="truncate">{item.label}</span>
                    {active ? (
                      <span
                        className="ml-auto h-1.5 w-1.5 rounded-full bg-brand-ring"
                        aria-hidden="true"
                      />
                    ) : null}
                  </Link>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
    </nav>
  );
}
