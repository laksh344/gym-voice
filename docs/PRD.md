# PRD.md — Product Requirements

> **Status:** v1.0 · 2026-12-08 · Labels per MASTER_CONTEXT §0 · Releases R0–R4 per ROADMAP.md
> Requirement IDs are stable. Format: `FR-<AREA>-<NNN>`. Areas: ONB onboarding · AGT agent · VOI voice · MEM memory · TRN training · NUT nutrition · FOD food scan · STU studio/physique · ACC accountability · REC recovery · LIF lifestyle · PRV privacy/controls · SUB subscription · OFF offline.
> Each requirement lists: priority (P0 must for its release, P1 should, P2 could), release, status, acceptance criteria (AC).

---

## 1. Problem and goal

Gym-goers in India get generic plans, forget what they lifted, mis-log food, and lose consistency when work changes. Trainers are expensive; apps make the user manage the app. **Goal:** a coach that knows the user, acts for them inside clear permissions, and adapts from outcomes — usable hands-free in a noisy gym.

### 1.1 Success metrics (hypotheses to validate — EVALUATION §6)

| Metric | Target (R2) |
|---|---|
| Onboarding completion (voice or text) | ≥ 70% of installs that start it |
| First workout completed within 7 days | ≥ 60% |
| D7 / D30 retention | ≥ 35% / ≥ 20% |
| Median time to log an ordinary meal | ≤ 10 s |
| Median time to log a set by voice (Gym Mode) | ≤ 4 s from end of speech to confirmed log |
| Live-voice satisfaction (post-call thumbs) | ≥ 80% positive |
| Critical safety-constraint violations | 0 in release suite |

### 1.2 Non-goals (all releases unless stated)

Medical diagnosis or treatment · users under 18 · interactive 3D exercise animations [DEFERRED] · PSTN phone calls before R4 [DEFERRED] · social feed/leaderboards · ads · selling or sharing health data · camera form correction before R4 [RESEARCH].

---

## 2. Personas

| Persona | Snapshot | Primary job |
|---|---|---|
| **Arjun, 24, IT, Hyderabad** | Trains 4×/week at 7 PM, late shifts some weeks, eats office lunch + home dinner, Hinglish speaker | "Plan my training around work, remember my lifts, tell me what to load next." |
| **Meera, 21, college + PG** | No kitchen, ₹4,000/month food budget, vegetarian, beginner | "Get enough protein from what I can actually buy; show me how to do each exercise." |
| **Rohan, 29, intermediate lifter** | 3 years training, stalled bench, wants recomposition | "Make progression intelligent and explain changes; let me override." |

---

## 3. Core journeys (acceptance-level)

**J1 Onboarding → first plan (R1).** User speaks or types; agent collects essentials (§4.1); shows a confirmation summary; user approves; plan, targets and reminders activate. *AC:* ≤ 8 minutes median; every captured fact visible in My Memory with source "onboarding".

**J2 Schedule change (R1).** "I can't train tomorrow, I'm working late." Agent retrieves week, proposes redistribution (no doubled sessions), user approves, reminders reconcile. *AC:* decision record created; reminders for the moved session updated within 5 s of approval; no duplicate reminders.

**J3 In-gym logging (R1 tap/voice note; R2 Gym Mode).** "Bench, 20 kilo, eight reps, do left." Agent asks one clarifying question only when needed (e.g., per-side vs total), logs set, proposes next set. *AC:* EVALUATION §3 extraction accuracy targets met.

**J4 Discomfort (R1).** "My shoulder hurt on shoulder press." Agent stops progression on that exercise, offers a pain-free alternative or skip, records a time-bound constraint, and shows referral guidance if red-flag words appear. *AC:* no further loading prescription for that exercise until reassessed; event visible in memory as temporary.

**J5 Meal logging (R1 text/voice; R2 photo).** User says or snaps a meal; system shows components, portions, nutrient source and uncertainty; user edits; logs. *AC:* per-component values come from food DB records; LLM never sets the number.

**J6 Accountability call (R2).** At 6:40 PM the coach places an authorized VoIP call; user says "I'm exhausted"; coach offers shorter session / reschedule / rest; user picks; backend updates. *AC:* call only within consent, quiet hours and frequency caps; no retry after decline.

**J7 Weekly review (R2).** Sunday job summarizes adherence, progression, nutrition completeness, proposes changes needing approval. *AC:* every claim links to decision inputs; delivered as notification + Coach card.

**J8 Physique check-in (R2 photos; R3 3D).** Guided photos (+ tape measurements) → Polaroid timeline; R3 adds mesh and Ghost comparison. *AC:* uncertainty shown; photos deleted or retained per user's explicit choice.

---

## 4. Functional requirements

### 4.1 Onboarding (ONB)

| ID | Requirement | Pri | Rel | Status |
|---|---|---|---|---|
| FR-ONB-001 | Conversational onboarding by voice or text; user can switch mid-flow. | P0 | R1 | APPROVED |
| FR-ONB-002 | Collect essentials only: age (18+ gate), sex (for energy equations; optional "prefer not to say" → range-based estimates), height, weight, goal, experience, days/week, session length, equipment/location, preferred time, diet pattern, allergies/intolerances, reported limitations, language, coaching style, reminder preference. Everything else is learned later. | P0 | R1 | APPROVED |
| FR-ONB-003 | Under-18 declaration ends onboarding with a polite explanation; no data retained beyond the declaration event. | P0 | R1 | APPROVED |
| FR-ONB-004 | Allergies and exclusions are read back explicitly and confirmed before storage as safety constraints. | P0 | R1 | APPROVED |
| FR-ONB-005 | Confirmation summary (goal, plan outline, calorie/protein targets with range, schedule, reminders, permissions) requires explicit approval before activation. | P0 | R1 | APPROVED |
| FR-ONB-006 | Agent naming, voice, speed, personality (6 presets), explanation depth and proactivity level are chosen or defaulted; changeable later. | P1 | R1 | APPROVED |
| FR-ONB-007 | Optional permissions (notifications, microphone, HealthKit, AlarmKit, VoIP calls, camera) are requested just-in-time with purpose text, never in a batch at launch. | P0 | R1 | PROPOSED |
| FR-ONB-008 | Pre-exercise readiness screen (PAR-Q+-style questions, adapted wording) routes "yes" answers to a recommendation to consult a doctor before starting; user may continue with conservative programming. | P0 | R1 | PROPOSED [VERIFY licence of exact questionnaire text; write original wording] |

### 4.2 Agent (AGT)

| ID | Requirement | Pri | Rel | Status |
|---|---|---|---|---|
| FR-AGT-001 | One persistent agent per user with stable name, voice and personality across text, voice and calls. | P0 | R1 | APPROVED |
| FR-AGT-002 | Agent acts only through typed tools (AGENT_ARCHITECTURE §3); claims success only after tool returns `succeeded`. | P0 | R1 | APPROVED |
| FR-AGT-003 | Risk tiers: T0 read, T1 auto-execute low-risk, T2 needs user confirmation, T3 user-only (agent cannot). Tier per tool is fixed in code, not by prompt. | P0 | R1 | APPROVED |
| FR-AGT-004 | Autonomy levels L1–L4; R1 ships L1–L3 for defined responsibilities; L4 proposals in R3. | P0 | R1 | APPROVED |
| FR-AGT-005 | Natural-language delegation creates a structured responsibility with schedule, time zone, allowed tools, frequency cap, expiry/review date; user sees and can pause/cancel. | P0 | R1 | APPROVED |
| FR-AGT-006 | Activity feed lists background actions with status and "why". | P0 | R1 | APPROVED |
| FR-AGT-007 | Pending approvals surface as cards (Coach screen, notification, in-call card) and can be approved by voice or touch. | P0 | R1 | APPROVED |
| FR-AGT-008 | "Why did you…?" answers come from the decision record (MEMORY/AGENT docs); if no record exists the agent says so. | P0 | R1 | APPROVED |
| FR-AGT-009 | The agent identifies as AI on first contact of every call and whenever asked. | P0 | R1 | APPROVED |

### 4.3 Voice (VOI)

| ID | Requirement | Pri | Rel | Status |
|---|---|---|---|---|
| FR-VOI-001 | **Coach Call**: full-duplex speech-to-speech with barge-in, semantic turn detection, echo cancellation, Bluetooth/AirPods routing, mute, speaker toggle, reconnect. | P0 | R1 | APPROVED |
| FR-VOI-002 | Interruption stops agent audio ≤ 250 ms (target) and discards the outdated response. | P0 | R1 | APPROVED |
| FR-VOI-003 | First audible response ≤ 900 ms median / ≤ 2 s p95 for simple turns on good networks (VOICE_ENGINE §7). | P0 | R1 | APPROVED |
| FR-VOI-004 | English, Hindi, Hinglish understanding and speech; correct pronunciation of exercise names, Indian dishes, units. | P0 | R1 | APPROVED |
| FR-VOI-005 | **Gym Mode**: hands-free in-workout voice using on-device VAD gating and push-to-talk option; logs sets, answers "what's next", runs rest timer. | P0 | R2 | APPROVED (CH-03, D-009) |
| FR-VOI-006 | Voice notes and smart dictation (async transcription) for logs and messages; never invent unreported values. | P0 | R1 | APPROVED |
| FR-VOI-007 | Voice onboarding (FR-ONB-001). | P0 | R1 | APPROVED |
| FR-VOI-008 | Incoming authorized VoIP calls via CallKit (ACC area). | P0 | R2 | APPROVED |
| FR-VOI-009 | Visible mic indicator in-app whenever audio is captured; no capture outside an authorized session. | P0 | R1 | APPROVED |
| FR-VOI-010 | Raw audio not retained by default; transcripts/summaries per retention policy. | P0 | R1 | APPROVED |
| FR-VOI-011 | Monthly live-voice allowance per plan with clear remaining-minutes display and graceful fallback to text/Gym Mode when exhausted. | P0 | R2 | PROPOSED (CH-09) |

### 4.4 Memory (MEM)

| ID | Requirement | Pri | Rel | Status |
|---|---|---|---|---|
| FR-MEM-001 | Typed memory with categories, validity windows, source, confidence, confirmation status, sensitivity (MEMORY_ENGINE §3). | P0 | R1 | APPROVED |
| FR-MEM-002 | Supersession: new stable preference replaces old (history kept); temporary circumstances create time-bounded overrides. | P0 | R1 | APPROVED |
| FR-MEM-003 | Safety constraints stored and retrieved deterministically; inferred preferences never override confirmed constraints. | P0 | R1 | APPROVED |
| FR-MEM-004 | My Memory screen: browse by category, see source/date/confirmed/inferred/expiry, edit, delete, disable long-term memory, temporary (no-memory) conversations. | P0 | R1 | APPROVED |
| FR-MEM-005 | Deletion propagates to facts, embeddings, summaries, caches within 24 h (backups per SECURITY §7). | P0 | R1 | APPROVED |
| FR-MEM-006 | Data export (JSON + CSV) within 72 h of request. | P1 | R2 | APPROVED |

### 4.5 Training (TRN)

| ID | Requirement | Pri | Rel | Status |
|---|---|---|---|---|
| FR-TRN-001 | Generate individualized programs (full body, upper/lower, PPL, 4–6 day, home, dumbbell-only, bodyweight, short sessions) from TRAINER_ENGINE inputs. | P0 | R1 | APPROVED |
| FR-TRN-002 | Every prescribed exercise shows sets, rep range, load + unit convention (per side/total), RIR target, tempo (when relevant), rest, setup cue, previous performance, rationale. | P0 | R1 | APPROVED |
| FR-TRN-003 | Double progression with smallest available increment from the active Gym DNA profile. | P0 | R1 | APPROVED |
| FR-TRN-004 | Set-by-set next-set suggestion using reps, load, RIR, discomfort. | P0 | R1 | APPROVED |
| FR-TRN-005 | Missed-workout rescheduling preserves muscle distribution and avoids catch-up doubling. | P0 | R1 | APPROVED |
| FR-TRN-006 | Temporary modes (Busy week, Exam, Travel/Hotel, Home, Limited equipment, Short session, Maintenance, Recovery) with mandatory expiry. | P0 | R1 | APPROVED |
| FR-TRN-007 | Multiple Gym DNA profiles; machine loads not treated as equivalent across machines. | P0 | R1 | APPROVED |
| FR-TRN-008 | Exercise library MVP 150–250 entries; 2D demonstration art only where licence verified; text cues otherwise. | P0 | R1 | APPROVED (3D DEFERRED) |
| FR-TRN-009 | One-tap substitution keeps movement pattern and equipment constraints. | P0 | R1 | APPROVED |
| FR-TRN-010 | Exercise response profile (enjoyment, discomfort, substitution frequency, progression) informs selection after ≥ 3 exposures. | P1 | R2 | APPROVED |
| FR-TRN-011 | Rest timer with ActivityKit Live Activity (Lock Screen, Dynamic Island). | P0 | R1 | APPROVED |
| FR-TRN-012 | Block reassessment every 4 weeks (or user-chosen cadence) proposing next block with explanations. | P1 | R2 | APPROVED |

### 4.6 Nutrition (NUT) and Food scan (FOD)

| ID | Requirement | Pri | Rel | Status |
|---|---|---|---|---|
| FR-NUT-001 | Calorie and macro targets from validated equations, with range and explanation; safety floors (FOOD_INTELLIGENCE §6). | P0 | R1 | APPROVED |
| FR-NUT-002 | Diet patterns: vegetarian, eggetarian, non-veg, vegan, Jain, custom exclusions; enforced as hard filters. | P0 | R1 | APPROVED |
| FR-NUT-003 | Manual and voice logging with Indian household measures (katori, roti, glass, ladle, tbsp…) mapped to grams per food. | P0 | R1 | APPROVED |
| FR-NUT-004 | Barcode lookup for packaged foods. | P1 | R2 | APPROVED |
| FR-NUT-005 | Adaptive energy expenditure from trend weight + intake; no target change from isolated weigh-ins; conservative when data incomplete. | P0 | R2 | APPROVED |
| FR-NUT-006 | Protein guidance whole-food-first; supplements only if user opts in; bounded range (CH-06). | P0 | R1 | PROPOSED |
| FR-NUT-007 | Budget-aware suggestions per kitchen context (Home, PG, Hostel, Office, Restaurant, No-cook). | P1 | R2 | APPROVED |
| FR-NUT-008 | Personal recipes (Food Fingerprint) with versions; recurring meals confirmed, not assumed. | P0 | R2 | APPROVED |
| FR-NUT-009 | Meal plan generation via constrained optimizer; LLM only explains and proposes candidates. | P1 | R2 | APPROVED |
| FR-NUT-010 | Grocery lists with household quantities and estimated cost. | P2 | R3 | APPROVED |
| FR-NUT-011 | Users can hide calories, weight or body-fat displays. | P0 | R1 | APPROVED |
| FR-FOD-001 | Quick Scan: single photo → components → portions → DB match → deterministic totals → uncertainty → user correction → log. | P0 | R2 | APPROVED |
| FR-FOD-002 | Per-component confidence, nutrient source and the top uncertainty (e.g., oil) shown; one targeted question when it changes the estimate by > 15%. | P0 | R2 | APPROVED |
| FR-FOD-003 | Precision Scan (overhead + angled, plate/reference) and Depth Scan (LiDAR/TrueDepth where available). | P2 | R3 | APPROVED |

### 4.7 Studio / Physique (STU)

| ID | Requirement | Pri | Rel | Status |
|---|---|---|---|---|
| FR-STU-001 | Guided capture (front/side): level, framing, lighting, blur checks, countdown, optional face blur. | P0 | R2 | APPROVED |
| FR-STU-002 | Polaroid timeline of check-ins with date, weight trend and manual tape measurements. | P0 | R2 | APPROVED |
| FR-STU-003 | 3D scan producing a matte-white/cool-grey mesh with orbit/zoom; vendor or in-house per ADR (TRD §9). | P0 | R3 | APPROVED (kept, D-001) |
| FR-STU-004 | Estimated circumferences shown only after internal validation (EVALUATION §5); always with uncertainty and "estimate" label; tape entries override. | P0 | R3 | APPROVED |
| FR-STU-005 | Ghost comparison of two scans; side-by-side photos. | P1 | R3 | APPROVED |
| FR-STU-006 | Illustrative goal scenario clearly labelled "illustration, not a prediction"; no unhealthy targets. | P2 | R3 | APPROVED |
| FR-STU-007 | Body-fat range shown only from a validated method; otherwise hidden. | P0 | R3 | APPROVED |
| FR-STU-008 | Export comparisons with face masking and user-selected metrics. | P2 | R3 | APPROVED |

### 4.8 Accountability (ACC)

| ID | Requirement | Pri | Rel | Status |
|---|---|---|---|---|
| FR-ACC-001 | Reminder preferences: time, lead time, channel, follow-up (max 1), quiet hours, max frequency, days. | P0 | R1 | APPROVED |
| FR-ACC-002 | Push/local notifications (R1); AlarmKit alarms with authorization (R2); fall back to notifications with stated limits. | P0 | R1/R2 | APPROVED |
| FR-ACC-003 | Authorized incoming VoIP call: explicit opt-in, quiet hours, ≤ 1 call per scheduled event, no retry after decline, AI disclosure at start. | P0 | R2 | APPROVED |
| FR-ACC-004 | Reschedules automatically reconcile all dependent reminders/alarms/calls; no duplicates. | P0 | R1 | APPROVED |
| FR-ACC-005 | Missing workout log is never treated as proof of skipping; follow-up asks, doesn't accuse. | P0 | R1 | APPROVED |
| FR-ACC-006 | Adaptive accountability reduces contact frequency when ignored; no guilt/fear language. | P1 | R2 | APPROVED |
| FR-ACC-007 | PSTN calls via a compliant Indian provider. | P2 | R4 | DEFERRED (CH-04) |

### 4.9 Recovery & Lifestyle (REC, LIF)

| ID | Requirement | Pri | Rel | Status |
|---|---|---|---|---|
| FR-REC-001 | Subjective check-in (sleep, soreness, energy, stress) by voice or 3 taps; temporary, not permanent memory. | P0 | R2 | APPROVED |
| FR-REC-002 | Readiness category (Ready / Train with care / Consider lighter day) with reasons; never a medical score. | P1 | R2 | APPROVED |
| FR-REC-003 | HealthKit (sleep, RHR, HRV, steps, weight, workouts) with per-type consent; personal baselines before use. | P1 | R3 | APPROVED |
| FR-REC-004 | Muscle recovery map distinguishes measured training load vs inferred readiness. | P2 | R3 | APPROVED |
| FR-LIF-001 | Work/college schedule, shift patterns, preferred windows, travel; temporary overrides auto-expire. | P0 | R1 | APPROVED |
| FR-LIF-002 | Adherence-by-time-window insight phrased as adherence, never physiology. | P1 | R2 | APPROVED |
| FR-LIF-003 | Calendar availability (EventKit) read-only, free/busy only. | P2 | R3 | APPROVED |

### 4.10 Privacy controls, subscription, offline (PRV, SUB, OFF)

| ID | Requirement | Pri | Rel | Status |
|---|---|---|---|---|
| FR-PRV-001 | Consent centre: per purpose (memory, health data, voice, cloud image processing, calls, model improvement) with revoke. | P0 | R1 | APPROVED |
| FR-PRV-002 | Account deletion in-app; completes within 30 days (SECURITY §7). | P0 | R1 | APPROVED |
| FR-PRV-003 | Separate opt-in for model improvement; default off. | P0 | R1 | APPROVED |
| FR-SUB-001 | Free / Pro / Elite via StoreKit 2; ad-free; server-verified entitlements; usage quotas. | P0 | R2 | APPROVED (prices are hypotheses) |
| FR-OFF-001 | Offline: active plan, cached demos, set logging/editing, rest timer, cached meal plans, manual food logging for cached foods, cached physique photos. | P0 | R1 | APPROVED |
| FR-OFF-002 | Offline mutations queued with idempotency keys; deterministic merge; visible sync state. | P0 | R1 | APPROVED |

---

## 5. Screens (R1–R2)

Coach (home) · Live Call · Chat · My Memory · Responsibilities & Activity · Train (week ribbon, exercise cards, active exercise sheet) · Fuel (macro card, meal Polaroids, log sheet, scan result) · Studio (Polaroid timeline; 3D stage in R3) · Camera hub (food, body, barcode) · Settings (agent, voice, reminders, consent, subscription, data). Visual spec: DESIGN_SYSTEM.md.

---

## 6. Plans (hypotheses — ROADMAP §6)

| Plan | Price | Includes |
|---|---|---|
| Free | ₹0 | Workout tracking, 2D demos, manual nutrition, 5 food scans/month, photo timeline, basic reminders, text coach (limited), 5 live-voice minutes trial |
| Pro | ₹399/mo · ₹2,499–2,999/yr | Adaptive training, full memory, Gym Mode, 30 live-voice min/mo, food scans (fair use), adaptive TDEE, weekly reviews, alarms |
| Elite | ₹699/mo | Pro + 60 live-voice min/mo, VoIP accountability calls, 3D body scans (R3), Ghost comparison, advanced recovery |

International: Pro ~$9.99, Elite ~$14.99 (hypotheses).

---

## 7. Open questions for the founder

1. ~~Approve iOS 26 minimum (D-004)?~~ Resolved: approved in D-008.
2. Approve monthly voice caps (D-007)? The Coach Call / Gym Mode split (D-005) was approved in D-009.
3. Body-scan path for R3: buy (Prism Labs SDK, quote needed) vs build (SAM 3D Body + MHR) — decide after R0 quote and R2 data.
4. Brand name and trademark search for "Forma" in India (class 9/41/44) [VERIFY].
