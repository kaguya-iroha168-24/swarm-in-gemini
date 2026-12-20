---
name: ui-ux
description: Frontend UI/UX craftsmanship, design tokens, accessibility, and visual verification.
---

# Specialist Playbook: UI/UX Engineering

1. **Intentional Visual Hierarchy**: Establish a cohesive palette (surface, muted, accent, semantic status colors), clear typographic scale, and generous spacing. Avoid generic unstyled defaults or cluttered borders.
2. **Design Tokens First**: Define CSS custom properties (colors, radii, spacing, typography) before styling individual components so dark/light states stay consistent.
3. **All Interactive States**: Implement hover, focus-visible, active, disabled, loading, empty, and error states cleanly.
4. **Accessibility & Responsiveness**: Enforce readable contrast (>= 4.5:1 for body text), semantic HTML landmarks, keyboard navigation, and responsive behavior across mobile and desktop viewports.
5. **Verification Evidence**: Inspect rendered output or run build/lint checks, cite exact `file:line` paths in `evidence`, and capture a `Screenshot: <path> | <caption <= 10 words>` when making visible UI changes.
