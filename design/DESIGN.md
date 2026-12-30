---
name: "AT Launcher"
description: "Dark-mode desktop launcher design system for AT Launcher, combining modern gallery sleek cover-art hierarchy with Linux mod management utility."
---

## Overview

AT Launcher is a desktop-first, dark-mode interface system built for Linux PC gamers who manage modded libraries across Steam and Proton. Inspired by modern desktop gallery editorial restraint and gallery-first library layout, it elevates game cover art as the primary visual anchor while keeping technical metadata (Steam IDs, Proton compatibility, Thunderstore mod counts, and system environment status) scannable and unobtrusive.

## Colors

"Unit violet" theme, inspired by the look of 90s mecha anime control rooms (an original design: no logos, names or characters from any series). Violet-black surfaces (`#0A0710` to `#2B1E44`), a violet primary (`#6A2FD0`) for primary buttons, acid green (`#A6E22E`, `accent`) for the selected item, focus and live data, alert orange (`#FF8A1F`) for section marks, corner ticks and warnings, and emergency red (`#FF3B4E`) for errors. Installed/active status keeps its own green (`#3DDC84`).

- **Signature details:** sharp 1–4px corners; panels carry an orange tick at the top-left corner and a violet one at the bottom-right; the primary button has a cut corner and a green underline; a faint hexagon grid on headers; soft scanlines over the window; `.at-hazard` stripes for notices.
- **Type:** headings in a heavy Mincho serif (Shippori Mincho B1, Japanese included), UI labels in Barlow Condensed capitals, data in Share Tech Mono.

```yaml
colors:
  accent: "#6A2FD0"
  vanilla: "#222936"
  on-vanilla: "#FFFFFF"
  success: "#3DDC84"
  on-success: "#052E16"
  success-container: "#14532D"
  on-success-container: "#BBF7D0"
  warning: "#FF8A1F"
  on-warning: "#451A03"
  light:
    primary: "#763FB3"
    on-primary: "#FFFFFF"
    primary-container: "#6A2FD0"
    on-primary-container: "#0E0D0E"
    secondary: "#6B5583"
    on-secondary: "#FFFFFF"
    secondary-container: "#E5CAFF"
    on-secondary-container: "#685280"
    tertiary: "#725C00"
    on-tertiary: "#FFFFFF"
    error: "#BA1A1A"
    on-error: "#FFFFFF"
    error-container: "#FFDAD6"
    on-error-container: "#93000A"
    background: "#FCF9F8"
    on-background: "#110B1A"
    surface: "#FCF9F8"
    surface-container-lowest: "#FFFFFF"
    surface-container-low: "#F6F3F2"
    surface-container: "#F0EDEC"
    surface-container-high: "#EBE7E7"
    surface-container-highest: "#EEE8F5"
    on-surface: "#110B1A"
    on-surface-variant: "#4B4452"
    outline: "#7D7483"
    outline-variant: "#CEC3D4"
  dark:
    primary: "#B48CFF"
    on-primary: "#470083"
    primary-container: "#6A2FD0"
    on-primary-container: "#0D0D0D"
    secondary: "#D7BCF1"
    on-secondary: "#3B2752"
    secondary-container: "#55406C"
    on-secondary-container: "#C8AEE2"
    tertiary: "#E6C453"
    on-tertiary: "#3C2F00"
    error: "#FF3B4E"
    on-error: "#690005"
    error-container: "#93000A"
    on-error-container: "#FFDAD6"
    background: "#0A0710"
    on-background: "#EEE8F5"
    surface: "#0A0710"
    surface-container-lowest: "#060409"
    surface-container-low: "#110B1A"
    surface-container: "#171024"
    surface-container-high: "#201633"
    surface-container-highest: "#2C2040"
    on-surface: "#EEE8F5"
    on-surface-variant: "#A496B8"
    outline: "#5B4778"
    outline-variant: "#2C2040"
```

## Typography

A technical geometric pairing balances launcher polish with Linux utility clarity. **Shippori Mincho B1** gives section titles, game titles, and navigation tabs crisp geometric authority. **Barlow** handles body copy, filter controls, and metadata with high legibility at small sizes. **Share Tech Mono** is used for Steam App IDs, version numbers, Wayland/Proton environment strings, and Thunderstore slugs.

```yaml
typography:
  display-lg:
    fontFamily: "Shippori Mincho B1"
    fontSize: 36px
    fontWeight: 700
    lineHeight: 42px
    letterSpacing: -0.5px
  display-lg-mobile:
    fontFamily: "Shippori Mincho B1"
    fontSize: 28px
    fontWeight: 700
    lineHeight: 34px
    letterSpacing: -0.25px
  headline-lg:
    fontFamily: "Shippori Mincho B1"
    fontSize: 24px
    fontWeight: 700
    lineHeight: 30px
    letterSpacing: -0.25px
  headline-md:
    fontFamily: "Shippori Mincho B1"
    fontSize: 18px
    fontWeight: 600
    lineHeight: 24px
    letterSpacing: 0px
  title-md:
    fontFamily: "Shippori Mincho B1"
    fontSize: 15px
    fontWeight: 600
    lineHeight: 20px
    letterSpacing: 0px
  body-lg:
    fontFamily: "Barlow"
    fontSize: 15px
    fontWeight: 400
    lineHeight: 22px
    letterSpacing: 0px
  body-md:
    fontFamily: "Barlow"
    fontSize: 13px
    fontWeight: 400
    lineHeight: 18px
    letterSpacing: 0px
  label-lg:
    fontFamily: "Barlow"
    fontSize: 13px
    fontWeight: 600
    lineHeight: 18px
    letterSpacing: 0.1px
  label-sm:
    fontFamily: "Barlow"
    fontSize: 11px
    fontWeight: 500
    lineHeight: 14px
    letterSpacing: 0.2px
  mono-sm:
    fontFamily: "Share Tech Mono"
    fontSize: 11px
    fontWeight: 400
    lineHeight: 16px
    letterSpacing: 0px
```

## Layout & Spacing

Desktop-first fluid workspace using a persistent left navigation rail (`240px` fixed width) paired with a fluid main content canvas (`padding: 24px` to `32px`). Game library grids use responsive CSS Grid (`grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6`) with `16px` (`gutter-md`) or `20px` gaps so tall `3:4` portrait cover art cards breathe without crowding. A strict `4px` / `8px` base spacing grid keeps controls, search pills, and card footers aligned.

```yaml
spacing:
  gutter-xs: 4px
  gutter-sm: 8px
  gutter-md: 16px
  gutter-lg: 24px
  gutter-xl: 32px
  section: 40px
  page-margin: 24px
```

## Elevation & Depth

Tonal layering replaces heavy drop shadows. The app shell sits on `surface` (`#0A0710`), the sidebar and elevated toolbars sit on `surface-container-low` (`#110B1A`), and interactive cards/inputs sit on `surface-container` (`#171024`) with subtle `1px` `outline-variant` borders only where separation is needed (e.g., search pills or status banners). Hovering a game cover card subtly brightens the surface and lifts the cover image slightly (`scale-[1.02]`) with a clean focus/hover ring.

## Shapes

Crisp, modern desktop radii: game cover art uses `md` (`8px`) to echo modern gallery clean rectangular posters, pill-shaped search inputs and status chips use `full` (`9999px`), and action buttons/containers use `DEFAULT` (`6px`) or `sm` (`4px`) for a precise, engineered feel.

```yaml
rounded:
  sm: 4px
  DEFAULT: 6px
  md: 8px
  lg: 12px
  xl: 16px
  full: 9999px
```

## Motion & Micro-interaction

Snappy, low-latency desktop feedback. Hovering game cards, tabs, and toolbar buttons transitions color, opacity, and subtle `transform` within `120ms` (`ease-out`). Nothing loops or bounces.

```yaml
motion:
  state-change:
    duration: 120ms
    delay: 0ms
    timingFunction: ease-out
  surface-enter:
    duration: 200ms
    delay: 0ms
    timingFunction: cubic-bezier(0.2, 0, 0, 1)
  surface-exit:
    duration: 140ms
    delay: 0ms
    timingFunction: cubic-bezier(0.3, 0, 1, 1)
```

## Voice & Content Strategy

- **Language & Tone:** Spanish (matching AT Launcher's native UI), direct, technical yet approachable. Avoid marketing fluff.
- **Capitalisation:** Sentence case for headings, buttons, and tabs (`Todos los juegos`, `Añadir juego`, `Filtrar y ordenar`).
- **Terminology:** Use `Biblioteca` (not `Tienda`), `Mods` (not `Complementos`), `Iniciar con Mods` / `Gestionar mods` for primary actions, `Proton` for Windows compatibility mode.
- **Numbers & Metadata:** Use `tabular-nums` and `mono-sm` for Steam IDs (`#100001`), mod counts (`11 mods`), and version tags (`v1.0.0`).

## Components

Component implementations live as individual HTML sticker sheet files in
`components/`. Each file contains the canonical, styled HTML components with
`<!-- COMPONENT: name -->` comment markers. Read each file before use.

- **Badge** → `@components/badge.html` — `badge-numeric`, `badge-dot`
- **Button** → `@components/button.html` — `button-primary`, `button-icon`, `button-with-icon`
- **Card** → `@components/card.html` — `card-elevated`, `card-action`, `card-interactive`, `card-interactive-2`
- **Searchbar** → `@components/searchbar.html` — `searchbar-standard`, `searchbar-with-suggestions`
- **Tabs** → `@components/tabs.html` — `tabs-horizontal`, `tabs-with-icon`
