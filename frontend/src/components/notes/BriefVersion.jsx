import { BRIEF_LABELS } from './briefLabels';

// 長片摘要的新舊版（後端 brief_version.py 判斷）；短片格式沒變，不標。
export default function BriefVersion({ value }) {
    if (!BRIEF_LABELS[value]) return null;
    const look = value === 'new'
        ? 'border-[var(--color-accent)] bg-[var(--color-accent-soft)] text-[var(--accent-cyan-text)]'
        : 'border-[var(--color-rule)] text-[var(--color-muted)]';
    return <span className={`inline-block whitespace-nowrap rounded-full border px-2 text-[12px] font-semibold leading-5 ${look}`}>{BRIEF_LABELS[value]}</span>;
}
