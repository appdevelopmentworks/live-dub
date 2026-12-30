import Link from "next/link";
import type { ReactNode } from "react";

const PAGES = [["/", "通訳"], ["/history", "履歴"], ["/measure", "測定"], ["/settings", "設定"], ["/check", "疎通確認"]] as const;

/** どの画面でも同じ、上の帯。children は右端に出す */
export function TopBar({ here, children }: { here: (typeof PAGES)[number][0]; children?: ReactNode }) {
  return (
    <header className="top">
      <strong>LiveDub</strong>
      <nav aria-label="画面">
        {PAGES.map(([href, name]) => <Link key={href} href={href} aria-current={href === here ? "page" : undefined}>{name}</Link>)}
      </nav>
      {children}
    </header>
  );
}
