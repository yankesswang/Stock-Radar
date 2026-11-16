# Dashboard Override

Applies to the home workbench, stock detail, portfolio, market, valuation, signal, and report pages.

## Product structure

- Treat Stock Radar as a decision workbench, not a marketing or newsletter page.
- Keep primary navigation stable. Put secondary analysis views in grouped menus or local tabs.
- Show the highest-value market state first, followed by sector context and macro detail.
- Keep every key route deep-linkable and preserve browser back behavior.

## Density and hierarchy

- Density target: 8/10. Prefer compact 8–16px component spacing and 24px section separation.
- Use one page `h1`; sections use sequential `h2` headings even when visually compact.
- Render prices, percentages, dates, and table values with tabular figures.
- Red/green state always includes a sign, arrow, icon, or text label.

## Interaction

- Interactive targets are at least 44×44px on coarse pointers.
- All async actions expose loading, success, empty, and recoverable error states.
- Search uses a combobox/listbox pattern with keyboard navigation, live result count, and request cancellation.
- Route changes move screen-reader focus to the main region; lazy routes use stable skeletons.
- Motion is limited to 150–300ms state feedback and respects reduced-motion preferences.

## Financial charts

- Time-series charts use line/candlestick forms; comparisons use sorted bars or tables.
- Do not rely on hue alone: add line styles, shape markers, arrows, or labels.
- Every chart needs a concise accessible name or nearby text summary; provide tabular data where practical.
- Loading, empty, and error chart states must be explicit rather than blank axes.
- Keep visible candles below 500 and aggregate or downsample very large series.

## Responsive rules

- Validate at 375, 768, 1024, and 1440px, plus phone landscape.
- Mobile presents core metrics first and moves secondary controls into an overflow sheet.
- Avoid nested page scrolling; sheets and popovers may scroll within the viewport.
- Fixed navigation must reserve document space and respect safe-area insets.
