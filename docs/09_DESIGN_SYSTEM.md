# Design system and asset guidelines

Brand: OpsPilot AI. Mark: hexagon + monitoring pulse, indicates infrastructure/reliability. Original vector mark included at assets/brand/logo.svg and favicon.svg. Not a trademark clearance or final legal brand review. Use SVG for vector, no third-party copied logos; provider wordmarks only after verifying brand permission. No stock photos necessary. Landing hero can use CSS/SVG architecture motif, not generated screenshots passed as real. Use actual screenshots after app implementation. Social preview planned 1280×640. Icons via Lucide React (24px viewBox, default 18px UI; 16 compact, 20 navigation, 24 empty state), accessible text labels; no custom icon for every provider.

| Token | Dark | Light |
|---|---|---|
| bg | #0B1120 | #F8FAFC |
| surface | #111B2E | #FFFFFF |
| raised | #18243A | #F1F5F9 |
| border | #334155 | #CBD5E1 |
| text | #E2E8F0 | #0F172A |
| muted | #94A3B8 | #475569 |
| primary | #38BDF8 | #0369A1 |
| ai | #A5B4FC | #4338CA |
| success | #34D399 | #047857 |
| warning | #FBBF24 | #92400E |
| critical | #F87171 | #B91C1C |
| focus | #38BDF8 | #0369A1 |

Use semantic tokens, not raw colors in features. Primary filled button text dark on cyan in dark theme, white on dark blue in light; contrast verify actual pair. Status label + icon, not color alone. Chart series colors differ via stroke/dash/legend; consistent metric units. Font Inter (system fallback sans), JetBrains Mono (monospace fallback) for logs/code, no requirement to distribute fonts; use locally installed or licensed webfont. Typography 12 caption/14 body/16 section/20 page/28 metric; line heights 1.4–1.6. Spacing 4/8/12/16/24/32; radius 6 inputs, 8 cards, 12 dialogs; borders 1px, restrained shadow. Layout desktop sidebar 224px, topbar 56px, content max 1600px, grid 12 columns gap16, card padding16–20. Breakpoints 768/1024/1280; collapse sidebar to drawer at narrow. Min target 44px touch; focus ring 2px. Motion 120–180ms, reduced-motion support. Use CSS custom properties, Tailwind mappings, shadcn base. Test contrast and accessibility, do not claim WCAG compliance without audit.

## Components
AppShell, ScopeSelector, EnvironmentBadge, StatusBadge, MetricCard, TimeRangePicker, SourceStatus, DataTable, EmptyState, ErrorState, LoadingSkeleton, EvidenceDrawer, IncidentTimeline, ToolExecutionRow, RCASummary, ApprovalDialog, TestProfileForm, RunStatusPanel, ConfirmDialog, Toast, Pagination, FilterBar, ChartPanel, AuditRow. Buttons primary/secondary/ghost/destructive; disabled text explains reason. Data tables keep header; avoid status colors for non-status decoration. Use native keyboard navigation and focus return after modal close.

## Icon map
Overview layout-dashboard; Projects folders; Environment layers; Resources server; Integrations plug; Incidents alert-triangle; Agent bot; Chat messages-square; Approvals shield-check; Cache database; Performance gauge; Scaling chart-no-axes-combined; Security shield-alert; Runbooks book-open; Reports file-text; Audit history; Settings settings; Health check-circle / alert-circle / circle-help. Prefer existing library icon names verified during install; no unlicensed provider assets.
