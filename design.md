# Design — Stock Radar

A locked Hallmark design system for the Stock Radar application. All frontend
pages share this system; page-level variation comes from data hierarchy, not a
new theme.

## Genre

Modern-minimal, technical and utilitarian. The interface is a decision
workbench for an investor who already understands market terminology.

## Macrostructure family

- App pages: **Workbench** — compact page heading, primary analysis surface,
  supporting evidence and actions. Data is the visual proof.
- Research pages: **Workbench / reading variant** — fixed stock context,
  scan-friendly section rhythm and restrained prose measure.
- Operational pages: **Workbench / command variant** — filters and current
  scope precede the decision queue.

## Theme

- Paper: cool engineered near-white; graphite in dark mode.
- Ink: cool charcoal, never pure black or white.
- Accent: electric cobalt used for focus, active state and the primary action.
- Financial semantics: green, red and amber are reserved for labelled data
  states and never act as the brand accent.

Canonical values live in `tokens.css`.

## Typography

- Display: Space Grotesk, weight 600–700, roman.
- Body: Inter, weight 400–600.
- Mono: JetBrains Mono, weight 400–600, for tickers and tabular figures.
- All data uses tabular numerals. Headings are never italic.

## Spacing

Four-point named scale from `--space-3xs` through `--space-4xl`. Page gutters
are fluid; dense components may compress internally but retain 44px touch
targets on coarse pointers.

## Motion

- Only opacity and transform animate.
- Easings: `--ease-out`, `--ease-in`, `--ease-in-out`.
- No decorative page reveals, parallax, bounce or infinite animation.
- Reduced-motion fallback is static or opacity-only at 150ms or less.

## Microinteractions stance

- Silent success; errors remain next to the action that caused them.
- Immediate visible focus ring with no animation.
- Menus open by click and keyboard, not hover alone.
- Destructive operations require explicit copy; routine updates remain direct.

## Navigation

N13 inline command-search pattern: wordmark, visible global ticker search,
grouped destinations, theme control and one compact “Add stock” action.

## CTA voice

- Primary: solid cobalt, 6px radius, short verb + object.
- Secondary: paper surface with a visible rule.
- Tertiary: typographic link with destination named.

## Per-page allowances

- Dashboard and research pages use no decorative enrichment; function carries
  the page.
- Charts may use a graphite plotting surface.
- Long reports use a 65ch reading column inside the wider workbench.
- App screens do not need a marketing footer. Long reading pages may use an
  Ft2 inline utility line.

## What pages MUST share

- Wordmark, N13 navigation and global search behaviour.
- Cobalt accent, fonts, spacing, radii, focus ring and semantic state colours.
- Flat ruled surfaces; no glass cards, gradient text or ornamental glows.
- Stacked page heading followed by controls and primary evidence.

## What pages MAY differ on

- Information density and column allocation.
- Table-to-card collapse strategy below 40rem.
- Whether stock context or operational scope becomes sticky at desktop width.

## Exports

### tokens.css

The canonical CSS export is [`tokens.css`](tokens.css).

### Tailwind v4 `@theme`

```css
@theme {
  --color-paper: oklch(98.5% 0.004 250);
  --color-ink: oklch(23% 0.02 258);
  --color-accent: oklch(58% 0.20 256);
  --font-display: "Space Grotesk", sans-serif;
  --font-body: "Inter", sans-serif;
  --font-mono: "JetBrains Mono", monospace;
  --spacing-md: 1rem;
  --text-md: 1.125rem;
  --ease-out: cubic-bezier(0.16, 1, 0.3, 1);
}
```

### DTCG `tokens.json`

```json
{
  "color": {
    "paper": { "$value": "oklch(98.5% 0.004 250)", "$type": "color" },
    "ink": { "$value": "oklch(23% 0.02 258)", "$type": "color" },
    "accent": { "$value": "oklch(58% 0.20 256)", "$type": "color" }
  },
  "font": {
    "display": { "$value": "Space Grotesk", "$type": "fontFamily" },
    "body": { "$value": "Inter", "$type": "fontFamily" },
    "mono": { "$value": "JetBrains Mono", "$type": "fontFamily" }
  },
  "space": { "md": { "$value": "1rem", "$type": "dimension" } }
}
```

### shadcn/ui CSS variables

```css
:root {
  --background: 98.5% 0.004 250;
  --foreground: 23% 0.02 258;
  --primary: 58% 0.20 256;
  --primary-foreground: 98.5% 0.004 250;
  --muted: 93.5% 0.012 250;
  --muted-foreground: 48% 0.016 256;
  --border: 87% 0.012 250;
  --input: 87% 0.012 250;
  --ring: 63% 0.19 256;
  --radius: 0.625rem;
}
```
