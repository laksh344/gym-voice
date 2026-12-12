# DESIGN_SYSTEM.md — SwiftUI Visual Specification

> **Status:** v1.0 · 2026-12-08 · Visual direction [APPROVED]: premium, light, calm, Apple-native, inspired by Binsoo's gallery aesthetic — **original assets and layouts only; never copy Binsoo artwork, layouts or branding.**
> Product feel: a personal physique studio, not a bodybuilding dashboard.

---

## 1. Principles

1. Calm canvas, one hero per screen (orb, Polaroid, macro card).
2. Numbers are crisp and honest: monospaced digits, units always shown, uncertainty visible.
3. Colour carries meaning only alongside text or shape (accessibility).
4. Motion explains state (listening, speaking, saving), never decorates.
5. Thumb-first in the gym: primary actions in the bottom 40% of the screen, ≥ 44×44 pt targets (≥ 56 pt for in-workout controls).

**Avoid [APPROVED]:** dark cyberpunk, neon glow, heavy gradients, glossy gaming HUDs, clutter, heavy skeuomorphism, beige paper, uncanny realistic body avatars, chart-heavy home screens, generic admin-dashboard chat UIs.

---

## 2. Colour tokens

### 2.1 Approved palette [APPROVED]
| Token | Hex | Use |
|---|---|---|
| canvasPrimary | #F7F7F9 | App background |
| surfaceCard | #FFFFFF | Polaroids, cards, sheets |
| surfaceMuted | #ECEEF2 | 3D stage, inactive controls |
| inkPrimary | #111111 | Headlines, primary controls, active borders |
| inkSecondary | #6B7280 | Secondary text |
| accentSaffron | #F6C445 | Selection dot, carbohydrate fills |
| accentAzure | #3898FF | Protein fills, measurement rings, motion |
| accentMint | #34C759 | Positive status fills |
| accentCoral | #F4846F | Fat fills, gentle warning fills |

### 2.2 Text-safe variants [APPROVED — D-015, CH-08]
Measured WCAG contrast (computed 2026-12-08):

| Pair | Ratio | Verdict |
|---|---|---|
| inkPrimary on surfaceCard | 18.88 | AAA |
| inkSecondary on surfaceCard | 4.83 | AA |
| inkSecondary on canvasPrimary | 4.52 | AA (just) |
| inkSecondary on surfaceMuted | 4.16 | **Fails AA** for body text |
| accentSaffron on white | 1.63 | Fails — never text |
| accentAzure on white | 2.96 | Fails text; marginal for graphics (needs 3:1) |
| accentMint on white | 2.22 | Fails — never text |
| accentCoral on white | 2.51 | Fails — never text |
| inkPrimary on accentSaffron | 11.60 | AAA (black text on saffron chip OK) |

New tokens (text and thin strokes on light surfaces). WCAG contrast against each light background, recomputed 2026-12-12 (WCAG 2.2 relative luminance):

| Token | Hex | surfaceCard `#FFFFFF` | canvasPrimary `#F7F7F9` | surfaceMuted `#ECEEF2` |
|---|---|---:|---:|---:|
| inkAzure | #1F6FD1 | 4.94 | 4.62 | **4.25 — fails** |
| inkSaffron | #8A6100 | 5.54 | 5.18 | 4.77 |
| inkMint | #1E7F3B | 5.06 | 4.72 | **4.35 — fails** |
| inkCoral | #B9452F | 5.31 | 4.96 | 4.57 |
| inkTertiary | #5B6270 | 6.13 | 5.73 | 5.28 |

Usage restrictions (part of the CH-08 approval):
- Normal-size text needs at least 4.5:1 (WCAG 2.2 SC 1.4.3). All five tokens pass on `surfaceCard` and `canvasPrimary`.
- **Never use `inkAzure` or `inkMint` for normal-size text on `surfaceMuted`.** Use `inkPrimary` or `inkTertiary` there (`inkSecondary` also fails on `surfaceMuted`, 4.16).
- These ratios hold only for opaque colours on exactly these backgrounds. Any opacity, blending, material or other background needs its own contrast check before use.
- The design-system package must test every permitted foreground/background pair against these thresholds, so a token or background change that breaks a pair fails CI.

Rules: accent fills (rings, bars, dots) always paired with a text label or icon; macro rings use ≥ 4 pt strokes; never use colour alone for state.

### 2.3 Dark appearance
R1–R2 ship light only (`.preferredColorScheme(.light)` at root) [PROPOSED]. A calm graphite dark theme (no neon) is designed in R3 with a full contrast pass.

---

## 3. Typography (SF Pro, Dynamic Type)

| Role | Text style | Weight | Tracking | Notes |
|---|---|---|---|---|
| Display (screen title) | `.largeTitle` | bold | −0.4 | "Train", "Fuel", "Studio" |
| Section title | `.title2` | semibold | −0.2 | |
| Card title | `.headline` | semibold | 0 | |
| Body | `.body` | regular | 0 | |
| Secondary | `.subheadline` | regular | 0 | inkSecondary |
| Caption / labels | `.caption` | medium | +0.2 | Uppercase only for tiny overlines |
| Telemetry numbers | `.title3` / `.body` | semibold | 0 | `.monospacedDigit()` always |
| Hero metric | `.system(size: 44)` scaled via `@ScaledMetric` | bold | −0.5 | e.g., remaining protein |

Support up to accessibility XL sizes: cards reflow vertically; telemetry rows wrap; nothing truncates numbers.

---

## 4. Layout, shape, elevation

| Token | Value |
|---|---|
| Spacing scale | 4, 8, 12, 16, 20, 24, 32, 40 pt |
| Screen margins | 20 pt (compact), 24 pt (regular width) |
| Card radius | 24 pt, `.continuous` [APPROVED] |
| Thumbnail radius | 14 pt [APPROVED] |
| Buttons | Capsule [APPROVED]; height 52 pt primary, 44 pt secondary |
| Shadow | black @ 6% opacity, y 8, blur 24 [APPROVED ~6%] |
| Polaroid inset | 12 pt white border, 36 pt bottom caption band |
| Active selection | 2 pt inkPrimary border + 8 pt saffron dot top-trailing [APPROVED] |
| Navigation | Floating frosted dock (system glass material on iOS 26; `.ultraThinMaterial` fallback) with solid black active capsule [APPROVED] |

---

## 5. Motion & haptics

| Interaction | Animation | Haptic |
|---|---|---|
| Card appear | `.spring(response: 0.45, dampingFraction: 0.85)` + opacity | — |
| Selection change | `.snappy(duration: 0.2)` | `.selection` |
| Set logged | checkmark draw 0.25 s | `.success` |
| Weight ruler tick | — | `.selection` per increment |
| Approval confirmed | card collapse into activity feed | `.success` |
| Error | gentle 2-pt shake ×2 | `.error` |
| Voice orb | state-driven (§6.1) | `.soft` impact on listen start |

Reduce Motion: replace springs with fades; orb shows static ring with state label; no parallax.

---

## 6. Components (SwiftUI)

### 6.1 VoiceOrb
States must reflect real audio state from `AudioSessionCoordinator` [APPROVED: no decorative fake states]:
| State | Visual |
|---|---|
| idle | Soft white sphere, subtle 6 s breathing (disabled with Reduce Motion) |
| listening | Inner ring reacts to mic RMS (clamped), saffron hairline |
| processing / tool running | Slow orbit of 3 dots; caption "Checking your last sessions…" when a tool runs > 700 ms |
| speaking | Outer waveform from output RMS |
| interrupted | Quick contraction (120 ms) then listening |
| reconnecting | Dashed ring + "Reconnecting…" |
| muted | Grey sphere + mic.slash |
VoiceOver: announces state changes politely; orb is not a button (separate Call/End buttons).

### 6.2 PolaroidCard
White surface, 24 pt radius, 12 pt inset media, caption band (title semibold, meta in inkSecondary, numbers monospaced). Used for meals, physique check-ins, the Studio hero.

### 6.3 Other components
| Component | Spec |
|---|---|
| CapsuleButton | Primary: inkPrimary fill, white label; Secondary: white fill, 1 pt #D9DCE2 stroke; Destructive: inkCoral label |
| SelectionChip | Capsule, 36 pt height; selected = 2 pt black border + saffron dot |
| DayRibbon | Horizontal scroll of 56×72 pt day tiles: training/rest/completed (mint check)/missed (coral dot + label)/rescheduled (arrow glyph) |
| ExerciseCard | Left 88×88 thumbnail (2D art or pattern icon); right: name, muscle tag, "3 × 8–10 · 20 kg/db · RIR 2 · rest 2:00", previous "Last: 18 kg × 10, 9, 8" |
| SetLedger | Rows: set #, type, load, reps, RIR, status; editable inline; offline badge if unsynced |
| HapticWeightRuler | Horizontal ruler snapping to **available increments of the active Gym DNA item**; shows unit convention ("per dumbbell") |
| RestTimer | Large monospaced countdown; mirrors Live Activity |
| MacroCard | Calories hero + three rings (protein azure, carbs saffron, fat coral) each with label, "logged / target g"; "estimate" badge if any component is low-confidence |
| UncertaintyBadge | "± 120 kcal" pill in inkSecondary on surfaceMuted→white background; tap for "why" |
| ApprovalCard | Title (what changes), before → after rows, reason (from decision record), Approve / Not now; expires label |
| MemoryRow | Value, source line, badges (Confirmed / Inferred / Temporary until …), chevron to details |
| ActivityRow | Icon, sentence, timestamp, status pill (Done / Needs you / Failed) |

### 6.4 Code conventions
```swift
public enum FormaColor {
    public static let canvasPrimary = Color("canvasPrimary", bundle: .module)   // #F7F7F9
    public static let inkAzure      = Color("inkAzure", bundle: .module)        // #1F6FD1
    // … every token lives in the asset catalog; no hex literals in feature code
}

public struct PolaroidCardStyle: ViewModifier {
    public func body(content: Content) -> some View {
        content
            .padding(12)
            .background(FormaColor.surfaceCard,
                        in: RoundedRectangle(cornerRadius: 24, style: .continuous))
            .shadow(color: .black.opacity(0.06), radius: 12, y: 8)
    }
}
```
Lint rule: feature modules may not use `Color(red:green:blue:)` or hex initializers.

---

## 7. Screen blueprints

**Coach (home):** header (agent name, status, memory & settings icons) → VoiceOrb (centre-top) → primary row [Call Coach (primary capsule) · Chat · Voice note · Camera] → "Today" stack: next workout card, nutrition mini-card, pending approvals, upcoming reminder/call, recent activity (max 3) → compact links to Studio / Train / Fuel. Max 5 cards before scroll.

**Live Call:** full-screen canvas, large orb, agent name, timer, connection quality dot; bottom controls: Mute · Speaker/Route · End (inkCoral fill, white glyph, labelled — white on accentCoral fails contrast); optional transcript drawer; action cards slide up above controls; minutes-remaining chip.

**Train:** title + Week/Month segmented control + program/profile/constraint chips → DayRibbon → exercise cards → floating "Start workout". Active exercise sheet: demo (2D), cues, set ledger, weight ruler, rep and RIR pickers, Log Set, rest timer, Swap, voice button.

**Fuel:** title + diet/phase chips → MacroCard → meal carousel of Polaroids (Breakfast, Lunch, Pre/Post-workout, Dinner) → Log options (Photo, Barcode, Voice, Search, Personal recipe, Repeat). Scan result sheet: components list with portions (household + grams), source, confidence, top uncertainty, Confirm & Log.

**Studio:** title + last check-in + weight trend → Hero Polaroid (R2: photo; R3: 3D stage on surfaceMuted with azure measurement rings and floating labels) → mode strip [Photos · 3D Scan · Ghost · Goal (illustration) · Timeline] → measurements list with ranges.

**My Memory:** search, category chips, MemoryRow list, global toggles at top.

---

## 8. Iconography, imagery, 3D
- SF Symbols, regular weight; custom glyphs drawn on the same grid.
- Food photography: editorial, natural light, white/steel plates; generated or stock images must be licensed and not misrepresent portions.
- 3D (R3 body scan only): matte white / cool grey material, soft studio lighting, no skin textures, no faces.
- Exercise art: 2D CC BY-SA 4.0 assets tinted inkPrimary on white; attribution in Credits.

---

## 9. Accessibility checklist (every screen)
VoiceOver labels with units ("20 kilograms per dumbbell"); Dynamic Type to AX5 without clipping; colour-independent state; Reduce Motion; Increase Contrast swaps inkSecondary → inkTertiary and adds 1 pt card strokes; captions/transcript available for every voice interaction; haptics optional.
