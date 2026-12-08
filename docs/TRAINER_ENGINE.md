# TRAINER_ENGINE.md — Adaptive Exercise Programming

> **Status:** v1.0 · 2026-12-08 · Implements FR-TRN-* · Tables in DATABASE_SCHEMA §4
> All numeric rules are [PROPOSED] defaults stored in versioned `ruleset_versions` and must be signed off by a certified strength coach before R1. The LLM explains and interprets feedback; this engine decides.

---

## 1. Evidence base (what the rules lean on)

- **ACSM 2026 position stand** (overview of 137 systematic reviews, >30,000 participants): any resistance training beats none; individualize for adherence; ~10 sets per muscle per week for hypertrophy; train major muscles at least twice weekly; training to failure, specific equipment types and advanced techniques are not required (V-20).
- RIR-based effort scale: Zourdos et al., *J Strength Cond Res* 2016 (RIR-based RPE scale).
- Volume dose–response: Schoenfeld, Ogborn & Krieger, *J Sports Sci* 2017.
- Proximity to failure: Refalo et al., *Sports Med* 2023 (meta-analysis).
- Population evidence ≠ individual response; the engine personalizes from logged outcomes, conservatively.

New papers never change production rules directly; changes go through review → new `ruleset_versions` row → A/B or staged rollout.

---

## 2. Inputs

Goal (hypertrophy, strength, recomposition, general fitness) · experience (novice < 6 months consistent; early-intermediate 6–24 months; intermediate 2–5 years) · days/week and preferred days · session minutes · active Gym DNA profile and increments · exercise preferences/dislikes · safety constraints and temporary movement cautions · logged performance (sets, reps, load, RIR) · adherence history · recovery signals (check-ins; HealthKit in R3) · nutrition phase (deficit/maintenance/surplus) · temporary modes · block position.

---

## 3. Program generation

### 3.1 Split selection

| Days/week | Novice | Early-intermediate+ |
|---|---|---|
| 2 | Full body ×2 | Full body ×2 |
| 3 | Full body ×3 | Full body ×3 or Upper/Lower/Full |
| 4 | Upper/Lower ×2 | Upper/Lower ×2 |
| 5 | Upper/Lower + Full, or PPL + Upper/Lower | PPL + Upper/Lower |
| 6 | Not default (offer 4–5) | PPL ×2 (only with ≥ 12 months history and user request) |

Short sessions (< 40 min): favour full body with supersets of non-competing patterns. Home/dumbbell/bodyweight: same split logic with filtered catalogue.

### 3.2 Weekly volume per muscle group (hard sets)

| Level | Start | Ceiling | Floor (maintenance) |
|---|---|---|---|
| Novice | 8–10 | 14 | 4 |
| Early-intermediate | 10–12 | 18 | 5 |
| Intermediate | 10–14 | 20 | 6 |

Each major muscle trained ≥ 2×/week when days ≥ 3. Hard set = working set ending within ~4 RIR.

### 3.3 Exercise selection
1. **Eligibility (exact filters):** equipment available in active profile; no conflict with safety constraints or active movement cautions (pattern-level, e.g., `vertical_press`, `deep_knee_flexion_loaded`); skill level ≤ user level (+1 with coaching cue); not marked "never" by user.
2. **Scoring:** pattern coverage need (horizontal/vertical push/pull, squat, hinge, lunge, carry, core) · target-muscle contribution · user preference · response profile (§8) · stability bonus (keep the same main lifts through a block) · fatigue cost · setup time (busy gyms) · equipment contention flag (user-reported).
3. **Structure per session:** 1–2 main compounds → 2–3 secondary → 1–3 accessories; order by fatigue and complexity.
4. **Rep ranges:** main compounds 5–10 (novice 6–12), secondary 8–12, isolation 10–20.
5. **Effort targets:** novice RIR 2–3; intermediate RIR 1–3; last set of isolation may go to RIR 0–1 by user choice; failure never prescribed on heavy compounds.
6. **Rest:** compounds 2–3 min, isolation 60–90 s; short-session mode may superset.
7. **Tempo:** default controlled ("2-0-1-0" style notation eccentric–pause–concentric–top) shown only when it matters for technique or a deliberate stimulus.

### 3.4 Session duration estimate
`minutes = warmup + Σ_exercises [sets × (reps × sec_per_rep + rest) + setup] / 60`, with `sec_per_rep` from tempo (default 3 s), `setup` 60–120 s by equipment. If estimate > available time: drop accessory sets first, then convert to supersets, then drop a secondary exercise; never drop all sets of a priority pattern.

### 3.5 Plan validator (must pass before showing a plan)
Volume within bounds per muscle · frequency rule · no safety conflicts · session fits time ±10% · load steps realizable with available equipment · no exercise both "disliked" and selected unless no alternative (then flagged) · progression caps (§4).

---

## 4. Progression

### 4.1 First exposure (calibration)
Ask for a load the user could do comfortably for ~12 reps (or propose a conservative start from bodyweight ratios for novices, reviewed table). Use the first working set's reps + RIR to estimate capacity: `e1RM ≈ load × (1 + (reps + RIR)/30)` (Epley with RIR adjustment) — used only to suggest the next set load, never shown as a 1RM claim.

### 4.2 Double progression (default)
For each exercise with rep range [lo, hi] and target RIR:
- **All working sets reach hi at ≥ target RIR** → next session: add the **smallest available increment** (§5); reps target resets toward lo+1.
- **Within range** → same load; aim +1 rep on at least one set.
- **Below lo on ≥ 2 sets in 2 consecutive sessions** → check flags (sleep, deficit, discomfort); if none, reduce load one step (≈ 5–10%) and rebuild.
- **Large relative jumps:** if the smallest increment is > 10% of current load (common with dumbbells), extend the rep ceiling to hi+2 before jumping, then drop reps to lo after the jump.
- **Caps:** never increase load and sets for the same exercise in the same week; ≤ 1 load step per session.

### 4.3 Set-by-set adjustment (in session)
| Observation after a set | Next-set suggestion |
|---|---|
| RIR ≥ target + 2 and reps ≥ hi | +1 increment (not on first-ever exposure) |
| RIR within ±1 of target | Keep |
| RIR ≤ target − 2 or reps < lo | −1 increment or −2 reps target |
| Form breakdown reported | Keep or reduce load; cue technique |
| Discomfort reported | Stop progression for this exercise; offer swap or skip (§7) |
| Rest much shorter than prescribed | Note; don't penalize; suggest rest |

### 4.4 Volume adaptation (weekly, R2)
Short post-session prompt for 1–2 trained muscles: soreness (0–3), pump/target feel (0–3), performance vs last time (↑/=/↓). Per muscle:
- performance ↑ and soreness ≤ 1 → +1–2 sets next week (≤ ceiling)
- performance = and soreness ≤ 2 → keep
- performance ↓ and soreness ≥ 2, or ↓ two weeks running → −2 sets; consider deload
Soreness/pump are not treated as proof of hypertrophy (APPROVED principle); they modulate volume conservatively.

### 4.5 Deloads and blocks
- 4-week blocks by default: W1 calibration/baseline → W2–W3 progression → W4 reassess (continue, or deload if triggered). No forced deload for novices.
- Triggers: performance regression on ≥ 2 main lifts over 2 sessions + high fatigue reports; ≥ 2 discomfort events in a week; user request.
- Deload: sets −40–50%, loads unchanged or −10%, RIR +1–2, 1 week.

---

## 5. Gym DNA (equipment) [APPROVED]

- Profiles: Commercial gym, Office gym, Apartment gym, Home, Travel/Hotel — each with equipment items.
- Item attributes: type, load mode (`per_side`, `total`, `stack`, `bodyweight`, `band`), increment list (e.g., dumbbells 2.5→30 kg step 2.5; stack 5 kg steps; plates 1.25/2.5/5/10/15/20 kg), bar weight, user nickname ("the blue cable on the left").
- **Load history is keyed by `(exercise_id, equipment_item_id)`** — machine and cable loads are never treated as equivalent across machines.
- Unit convention shown everywhere: "20 kg per dumbbell" vs "40 kg total".
- R4 [RESEARCH]: photo-based inventory proposal, user confirms each item.

---

## 6. Scheduling & temporary modes

### 6.1 Missed workout
1. Identify remaining days this week and constraints (availability, temporary modes).
2. For each missed muscle group, compute recovery spacing (≥ 48 h before the next heavy session of the same group).
3. Options generated: (a) shift remaining sessions by one day if the week allows; (b) merge priority sets into remaining sessions, ≤ 1.25× planned session volume and within time; (c) drop lowest-priority accessories; (d) accept lower weekly volume (preferred over cramming).
4. Never double a session; present ≤ 2 options; decision record.

### 6.2 Temporary modes (must have expiry)
| Mode | Effect |
|---|---|
| Busy Workweek / Exam | Sessions ≤ user minutes; volume ×0.6–0.8; priority lifts kept |
| Travel / Hotel Gym | Switch to travel profile; dumbbell/bodyweight substitutions |
| Home Workout / Limited Equipment | Profile switch; pattern-preserving swaps |
| Short Session | Superset-first templates |
| Maintenance | Volume to floor (§3.2); loads held |
| Recovery | Volume ×0.5, RIR +2, mobility emphasis |
Expiry restores the base program; user notified.

---

## 7. Discomfort, pain and red flags

- **Discomfort on an exercise:** stop progression for that exercise; offer a pattern-preserving alternative that avoids the painful position, or skip; record episodic event + temporary caution (14 days default); next exposure starts at last comfortable load. Never "push through".
- **Repeated discomfort (≥ 2 in 14 days on the same pattern):** suggest seeing a qualified professional (physiotherapist/doctor); ask before creating a longer restriction.
- **Red flags** (chest pain, fainting, unusual breathlessness, numbness/tingling spreading, sudden severe pain, pop/snap with swelling): end session guidance, advise urgent medical care (India emergency 112), log, pause programming until the user confirms they're cleared.
- The engine never labels injuries or diagnoses; wording: "Let's avoid that movement for now."

---

## 8. Personal exercise response profile

Per `(user, exercise)`: exposures, adherence (completed/prescribed), enjoyment (EWMA of 1–5 ratings), discomfort events, substitution count, technique confidence, e1RM trend slope, recovery compatibility (performance next session after it). Used after ≥ 3 exposures to bias selection (enjoyment and adherence weighted highest), with a stability penalty to avoid frequent changes. Users see "why this exercise" from these fields.

---

## 9. Exercise catalogue

MVP 150–250 exercises. Record: canonical slug `id`, names + aliases (English, Hindi transliteration, gym slang), movement pattern, primary/secondary muscles, equipment, load mode, difficulty, setup + execution cues (coach-reviewed), common mistakes, contraindication tags (pattern-level, not diagnoses), substitutes (ranked), default rep range, `seconds_per_rep`, asset references.

**Demonstration assets:** 2D vector art derived from Workout Guide / Everkinetic artwork (CC BY-SA 4.0) as identified via GymMane's credits (V-26):
- Use artwork only, never GymMane's GPLv3 app code.
- Attribute creators in-app (Settings → Credits) and per asset in `asset_licenses`.
- Adapted artwork stays CC BY-SA 4.0 and must be publishable under that licence.
- Exercises without verified art show text cues + simple original diagrams.
- Interactive 3D animations: [DEFERRED by founder].

---

## 10. Outputs and records

Every plan, progression change, deload, swap and reschedule writes a `coach_decisions` row: inputs (set IDs, memory fact IDs, check-ins), ruleset version, previous → proposed state, confidence, approval requirement, execution status. Explanations are rendered from this row (e.g., "I kept your dumbbell press at 15 kg because your last two sessions were below 8 reps.").
