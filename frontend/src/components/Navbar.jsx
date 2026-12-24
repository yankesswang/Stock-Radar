import { useState, useEffect, useRef } from 'react';
import { Link, useLocation } from 'wouter';
import {
  PlusCircle,
  Radar,
  Briefcase,
  CalendarDays,
  BarChart3,
  Bell,
  Target,
  Globe2,
  ChevronDown,
  LayoutList,
  Menu,
  NotebookText,
  X,
  MessageSquare,
  Waves,
  Zap,
} from 'lucide-react';
import GlobalSearch from './GlobalSearch';
import ThemeToggle from './ThemeToggle';

const NOTES = { href: '/notes', label: '筆記', icon: NotebookText,
  match: ['/finance-digest', '/video-notes', '/podcast-notes'] };

// Most-used links stay flat on the bar.
const PRIMARY = [
  { href: '/', label: 'Home' },
  { href: '/portfolio/gsheet', label: 'Portfolio', icon: Briefcase, matchPrefix: '/portfolio' },
  { href: '/valuations', label: 'Valuations', icon: BarChart3 },
  NOTES,
];

// Everything else is grouped into dropdowns — each item appears exactly once.
//
// 「分析」原本平攤 11 個項目，其中三組是同一件事的不同切面（市場／戰情／財報）。
// 現在一個切面群只放一個入口，同群的其他頁走頁內分頁（components/ClusterTabs.jsx），
// 順序就是看盤的順序：大盤 → 今天發生什麼 → 我要做什麼 → 為什麼 → 橫向比較。
const GROUPS = [
  {
    label: '分析',
    icon: Radar,
    items: [
      { href: '/macro', label: '市場', icon: Globe2, hint: 'Macro · 板塊 RS',
        match: ['/macro', '/sectors'] },
      { href: '/live', label: '盤中戰情', icon: Zap, hint: '即時新聞 · 異常漲跌 · 經理人盤中決策',
        match: ['/live'] },
      { href: '/war-room', label: 'War Room', icon: Radar, hint: '戰情室 · 盤後復盤 · 訊號雷達 · 新聞線／市場日報',
        match: ['/war-room', '/review', '/signals'] },
      { href: '/options-flow', label: '選擇權大單', icon: Waves, hint: '持倉／觀察名單的大單排行 · 隔日 OI 確認',
        match: ['/options-flow'] },
      { href: '/earnings', label: '財報', icon: CalendarDays, hint: '行事曆 · 結論 · 論點追蹤',
        match: ['/earnings'] },
      { href: '/compare', label: 'Compare', icon: BarChart3, hint: '同業橫向比較' },
    ],
  },
  {
    // 自己維護的清單與通知 —— 是輸入，不是分析結果，所以不掛在「分析」下面。
    label: '監控',
    icon: Bell,
    items: [
      { href: '/alerts', label: '價格警報', icon: Bell },
      { href: '/watchlists', label: '觀察清單', icon: LayoutList },
      { href: '/mimi-watchlist', label: 'Mimi 清單', icon: Target },
      { href: '/qa', label: '問答紀錄', icon: MessageSquare, hint: '個股問答的統一紀錄' },
    ],
  },
];

export default function Navbar() {
  const [location] = useLocation();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [openGroup, setOpenGroup] = useState(null);
  const headerRef = useRef(null);

  const isActive = (href, matchPrefix) => {
    if (matchPrefix) return location.startsWith(matchPrefix);
    return location === href || (href !== '/' && location.startsWith(href));
  };
  // 群組項目代表整個切面群（市場 = /macro + /sectors …），在群內任一頁都要亮著
  const itemActive = (it) =>
    (it.match || []).some((m) => location.startsWith(m)) || isActive(it.href, it.matchPrefix);

  // Close the mobile drawer whenever the route changes (a link was tapped).
  useEffect(() => {
    setMobileOpen(false);
    setOpenGroup(null);
  }, [location]);

  useEffect(() => {
    const closeMenus = (event) => {
      if (event.type === 'keydown' && event.key !== 'Escape') return;
      if (event.type === 'pointerdown' && headerRef.current?.contains(event.target)) return;
      setMobileOpen(false);
      setOpenGroup(null);
    };
    document.addEventListener('keydown', closeMenus);
    document.addEventListener('pointerdown', closeMenus);
    return () => {
      document.removeEventListener('keydown', closeMenus);
      document.removeEventListener('pointerdown', closeMenus);
    };
  }, []);

  return (
    <header ref={headerRef} className="fixed inset-x-0 top-0 z-[var(--z-sticky-nav)] border-b border-[var(--color-rule)] bg-[color-mix(in_oklch,var(--color-paper)_94%,transparent)] backdrop-blur-md">
      <nav className="mx-auto w-full max-w-[1440px]" aria-label="主要導覽">
        <div className="px-3 py-2.5 lg:px-6">
          <div className="flex items-center gap-2.5 lg:gap-4">
            <Link href="/" className="flex shrink-0 cursor-pointer items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-[var(--radius-control)] border border-[var(--color-rule-strong)] bg-[var(--color-graphite)] text-[var(--color-accent)]">
                <Radar size={17} aria-hidden="true" />
              </div>
              <span className="hidden font-[var(--font-display)] text-[15px] font-bold tracking-[-0.03em] sm:block">
                Stock<span className="text-[var(--color-accent)]">Radar</span>
              </span>
            </Link>

            <div className="flex-1 min-w-0 xl:flex-initial xl:shrink-0">
              <GlobalSearch />
            </div>

            {/* Desktop inline nav — only when wide enough to not overlap the
                search box (needs ~1280px for all 7 items + search + Add). */}
            <div className="hidden xl:flex flex-1 min-w-0 items-center justify-end gap-1">
              {PRIMARY.map((item) => (
                <NavLink
                  key={item.href}
                  href={item.href}
                  active={itemActive(item)}
                  icon={item.icon}
                >
                  {item.label}
                </NavLink>
              ))}

              {GROUPS.map((group) => (
                <NavGroup
                  key={group.label}
                  group={group}
                  itemActive={itemActive}
                  open={openGroup === group.label}
                  setOpen={(next) => setOpenGroup(next ? group.label : null)}
                />
              ))}
            </div>

            <ThemeToggle className="hidden xl:inline-flex h-9 w-9" size={15} />

            <Link
              href="/add-stock"
              className={`hidden xl:inline-flex shrink-0 items-center gap-1.5 px-3.5 py-2 rounded-[var(--radius-control)] border text-sm font-semibold cursor-pointer transition-[transform,opacity] duration-200 ${
                isActive('/add-stock')
                  ? 'border-[var(--color-accent)] bg-[var(--color-accent-hover)] text-[var(--color-accent-ink)]'
                  : 'border-[var(--color-accent)] bg-[var(--color-accent)] text-[var(--color-accent-ink)] hover:-translate-y-px active:translate-y-0'
              }`}
            >
              <PlusCircle size={14} />
              Add
            </Link>

            <div className="shrink-0 xl:hidden">
              <NavLink href={NOTES.href} active={itemActive(NOTES)}>{NOTES.label}</NavLink>
            </div>
            {/* Mobile: theme toggle + hamburger (hidden on desktop) */}
            <ThemeToggle className="xl:hidden h-10 w-10" size={17} />
            <button
              type="button"
              onClick={() => setMobileOpen((v) => !v)}
              aria-label={mobileOpen ? '關閉選單' : '開啟選單'}
              aria-expanded={mobileOpen}
              aria-controls="mobile-navigation"
              className="xl:hidden shrink-0 inline-flex items-center justify-center w-10 h-10 rounded-[var(--radius-control)] border border-[var(--color-rule)] bg-[var(--color-surface)] text-[var(--color-ink-2)]"
            >
              {mobileOpen ? <X size={18} /> : <Menu size={18} />}
            </button>
          </div>

          {/* Mobile drawer */}
          {mobileOpen && (
            <div
              id="mobile-navigation"
              aria-label="行動版導覽"
              className="mobile-nav-sheet xl:hidden flex flex-col gap-1"
            >
              {PRIMARY.filter(item => item !== NOTES).map((item) => (
                <MobileLink
                  key={item.href}
                  href={item.href}
                  active={itemActive(item)}
                  icon={item.icon}
                >
                  {item.label}
                </MobileLink>
              ))}

              {GROUPS.map((group) => {
                const GroupIcon = group.icon;
                return (
                  <div key={group.label} className="mt-2">
                    <div className="flex items-center gap-2 px-3 py-1.5 text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                      {GroupIcon && <GroupIcon size={12} />}
                      {group.label}
                    </div>
                    {group.items.map((it) => (
                      <MobileLink
                        key={it.href}
                        href={it.href}
                        active={itemActive(it)}
                        icon={it.icon}
                      >
                        {it.label}
                      </MobileLink>
                    ))}
                  </div>
                );
              })}

              <Link
                href="/add-stock"
                className={`mt-3 inline-flex items-center justify-center gap-1.5 px-3.5 py-2.5 rounded-[var(--radius-control)] border border-[var(--color-accent)] text-sm font-semibold cursor-pointer ${
                  isActive('/add-stock')
                    ? 'bg-[var(--color-accent-hover)] text-[var(--color-accent-ink)]'
                    : 'bg-[var(--color-accent)] text-[var(--color-accent-ink)]'
                }`}
              >
                <PlusCircle size={14} />
                Add Stock
              </Link>
            </div>
          )}
        </div>
      </nav>
    </header>
  );
}

// Full-width tap target used inside the mobile drawer.
function MobileLink({ href, active, children, icon: Icon }) {
  return (
    <Link
      href={href}
      className={`flex items-center gap-2.5 rounded-[var(--radius-control)] px-3 py-2.5 text-sm font-medium cursor-pointer ${
        active
          ? 'bg-[var(--color-accent-soft)] text-[var(--color-accent-hover)]'
          : 'text-[var(--color-ink-2)] active:bg-[var(--color-paper-2)]'
      }`}
    >
      {Icon && <Icon size={15} aria-hidden="true" />}
      {children}
    </Link>
  );
}

function NavLink({ href, active, children, icon: Icon }) {
  return (
    <Link
      href={href}
      className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border font-medium cursor-pointer whitespace-nowrap px-3 py-1.5 text-xs ${
        active
          ? 'bg-[var(--color-accent-soft)] text-[var(--color-accent-hover)] border-[var(--color-accent)]'
          : 'text-[var(--color-ink-2)] border-transparent hover:text-[var(--color-ink)] hover:border-[var(--color-rule)]'
      }`}
    >
      {Icon && <Icon size={12} aria-hidden="true" />}
      {children}
    </Link>
  );
}

// Hover-opened dropdown (the inner padding bridges button→panel so it stays open).
function NavGroup({ group, itemActive, open, setOpen }) {
  const { label, icon: Icon, items } = group;
  const anyActive = items.some(itemActive);
  return (
    <div className="relative shrink-0">
      <button
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        onKeyDown={(event) => { if (event.key === 'Escape') setOpen(false); }}
        className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border font-medium cursor-pointer whitespace-nowrap px-3 py-1.5 text-xs ${
          anyActive
            ? 'bg-[var(--color-accent-soft)] text-[var(--color-accent-hover)] border-[var(--color-accent)]'
            : 'text-[var(--color-ink-2)] border-transparent hover:text-[var(--color-ink)] hover:border-[var(--color-rule)]'
        }`}
      >
        {Icon && <Icon size={12} />}
        {label}
        <ChevronDown size={12} className={`opacity-60 transition-transform duration-200 ${open ? 'rotate-180' : ''}`} />
      </button>
      {open && <div className="absolute right-0 top-full pt-2 z-[var(--z-dropdown)]">
        <div role="menu" aria-label={label} className="min-w-[220px] rounded-[var(--radius-card)] border border-[var(--color-rule)] bg-[var(--color-surface)] p-1.5 shadow-[0_1px_2px_var(--card-shadow)]">
          {items.map((it) => {
            const active = itemActive(it);
            const ItemIcon = it.icon;
            return (
              <Link
                key={it.href}
                href={it.href}
                role="menuitem"
                className={`flex items-start gap-2.5 rounded-[var(--radius-control)] px-3 py-2 text-xs font-medium cursor-pointer ${
                  active
                    ? 'bg-[var(--color-accent-soft)] text-[var(--color-accent-hover)]'
                    : 'text-[var(--color-ink-2)] hover:text-[var(--color-ink)] hover:bg-[var(--color-paper-2)]'
                }`}
              >
                {ItemIcon && <ItemIcon size={13} aria-hidden="true" className="mt-0.5 shrink-0" />}
                <span className="min-w-0">
                  {it.label}
                  {/* 群內有哪幾個分頁，在下拉就說清楚 —— 不然「市場」看不出含板塊 RS */}
                  {it.hint && (
                    <span className="block text-[10.5px] font-normal text-[var(--text-muted)]">{it.hint}</span>
                  )}
                </span>
              </Link>
            );
          })}
        </div>
      </div>}
    </div>
  );
}
