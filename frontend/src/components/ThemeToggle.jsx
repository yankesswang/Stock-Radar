import { Sun, Moon, Monitor } from 'lucide-react';
import { useTheme } from '../useTheme';

const ICON = { light: Sun, dark: Moon, system: Monitor };

/** 一顆按鈕循環「亮 → 暗 → 跟隨系統」，圖示跟著目前偏好走 */
export default function ThemeToggle({ className = '', size = 16 }) {
  const { pref, cycle, label } = useTheme();
  const Icon = ICON[pref] ?? Sun;
  const title = `主題：${label}（點擊切換）`;
  return (
    <button
      type="button"
      onClick={cycle}
      title={title}
      aria-label={title}
      className={`inline-flex shrink-0 items-center justify-center rounded-[var(--radius-control)] border border-[var(--color-rule)] bg-[var(--color-surface)] text-[var(--color-ink-2)] hover:text-[var(--color-ink)] hover:border-[var(--color-rule-strong)] active:bg-[var(--color-paper-2)] ${className}`}
    >
      <Icon size={size} />
    </button>
  );
}
