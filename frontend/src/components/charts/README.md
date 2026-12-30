# Charts (bklit-ui)

Copied from the bklit-ui registry (https://ui.bklit.com/r/registry.json) on 2026-12-01: area, bar, line, ring, gauge,
heatmap, radial, pie, sparkline and live-line charts with their registry dependencies. Pages use the wrappers in
`src/components/viz.tsx`, not these files directly. Colours come from the `--chart-*` tokens in `src/index.css`.

Local changes:
- `font-mono` became `tabular-nums`; weights stay at 400/500 (the UI has no 700).
- `bar-y-axis.tsx`: labels use the whole left margin (`maxWidth`), not 70px.
- `gauge.tsx` / `chart-stat-flow.tsx`: with an empty `defaultLabel` the center value sits in the middle (no top padding,
  no empty label line).
