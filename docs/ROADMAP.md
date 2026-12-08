# ROADMAP.md — Development Milestones

> **Status:** v1.0 · 2026-12-08 · Timelines assume **one full-time-equivalent engineer** using AI coding agents, plus part-time contractors (designer, certified strength coach reviewer, registered dietitian reviewer, privacy counsel). Halve velocity if part-time. Phases overlap; voice risk is tested first.

---

## 1. Principles

1. **Kill the biggest risks first:** (a) natural Hinglish voice in a noisy gym, (b) users actually logging by voice, (c) willingness to pay, (d) data licences.
2. Ship thin vertical slices on real phones in real gyms; measure on Indian 4G/5G.
3. Every phase ends with an evaluation gate (EVALUATION.md). No gate, no next phase.
4. Nothing moves from [PROPOSED] to built without founder sign-off in the Decision Log.

---

## 2. R0 — Validation (weeks 1–6)

| # | Deliverable | Exit evidence |
|---|---|---|
| R0-1 | Voice benchmark harness: 40 scripted Hinglish gym utterances × 4 stacks (VOICE_ENGINE §8) recorded in 3 gyms + quiet room | Latency, WER on numbers/exercise names, interruption stop time, cost/min per stack |
| R0-2 | Rough prototype (TestFlight): push-to-talk set logger + 1 Coach Call flow + manual food log | Works on iPhone 12–17 on Jio/Airtel 4G and Wi-Fi |
| R0-3 | Pilot: 20 gym-goers in Hyderabad for 2 weeks | Voice-logging usage, qualitative interviews |
| R0-4 | 15 customer interviews, 3 trainer interviews, 2 dietitian interviews | Synthesized problems ranked |
| R0-5 | Licence actions: written request to ICMR-NIN for IFCT 2017 electronic use; INDB licence check; ODbL counsel note; GymMane art per-asset audit (CC BY-SA 4.0, no GPL code) | Written answers / counsel memo |
| R0-6 | Landing page + waitlist + pricing test (₹199 / ₹399 / ₹699 anchors) | ≥ 5 of 20 pilot users prepay ₹199 founding price |
| R0-7 | Body-scan vendor quote (Prism Labs) and SAM 3D Body spike on 10 volunteers | Cost/scan, latency, visual quality |

**Kill / pivot criteria (any one triggers a founder review):**
- < 40% of pilot users still log by voice in week 2.
- Best stack fails: median first-audio > 1.5 s on Indian 4G, or number-extraction accuracy < 90% in gym noise.
- < 5 of 20 prepay.
- Blended voice cost makes Pro contribution margin < 25% at proposed caps (§6).

---

## 3. R1 — Closed beta / MVP (weeks 7–20)

**Scope (P0 from PRD for R1):** onboarding (voice/text), Coach home, Coach Call, chat, voice notes, memory + My Memory, safety constraints, training engine + set logging + Live Activity rest timer, Gym DNA (manual), schedule + temporary modes + rescheduling, push/local reminders, manual/voice food logging (USDA FDC + licensed Indian data), targets with floors, decision records + "why", consent centre, deletion, offline workouts.

| Milestone | Weeks | Contents |
|---|---|---|
| M1 Foundation | 7–9 | Repo, CI, design system package, auth (Sign in with Apple), API skeleton, Postgres schema v1 + RLS, audit log, consent |
| M2 Memory + agent core | 9–12 | Tool gateway, risk tiers, memory extraction/retrieval, safety constraints, chat agent, decision records |
| M3 Training | 11–15 | Exercise catalogue (150+), program generator, progression, Train UI, offline logging + sync, Live Activity |
| M4 Voice | 12–16 | LiveKit + chosen realtime model, Coach Call UI, interruption, tool calls in-call, voice onboarding |
| M5 Nutrition basics | 14–18 | Food DB import, household measures, voice/text logging, targets, Fuel UI |
| M6 Accountability + scheduling | 16–19 | Responsibilities, scheduler, notifications, reconciliation |
| M7 Beta hardening | 19–20 | Release test suite (EVALUATION §7), privacy review, TestFlight to 100 users |

**Gate G1:** EVALUATION §7 R1 suite passes with zero safety-critical failures; median voice first-audio ≤ 900 ms on Wi-Fi; crash-free sessions ≥ 99.5%.

---

## 4. R2 — Public launch, India iOS (weeks 21–36)

Gym Mode voice · AlarmKit alarms · incoming VoIP accountability calls (CallKit/PushKit) · adaptive TDEE · Quick Scan food photos · personal recipes · barcode · recovery check-ins · Polaroid timeline + manual measurements · weekly reviews · block reassessment · exercise response profiles · StoreKit 2 subscriptions + quotas · data export · App Store submission.

**Gate G2:** food Quick Scan meets EVALUATION §4 targets on the held-out Indian set or ships with "estimate" UX and mandatory review; D7 ≥ 30% in beta cohort; unit economics within §6 bounds; DPDP/SPDI compliance checklist (SECURITY §9) signed by counsel.

---

## 5. R3 and later

| Release | Window (indicative) | Items |
|---|---|---|
| R3 | months 10–15 | 3D body scan (buy or build, ADR-009), Ghost comparison, illustrative goal scenario, Precision food scan, HealthKit baselines + recovery map, grocery lists, Apple Watch logger, curated evidence RAG |
| R4+ | after PMF | Camera form feedback [RESEARCH], equipment photo inventory, PSTN calls [DEFERRED], Android, more Indian languages, gym partnerships, trainer collaboration |
| — | not planned | Interactive 3D exercise animations [DEFERRED by founder] |

---

## 6. Unit economics model (planning estimates, re-run after R0)

**Assumptions:** ₹88/US$; App Store prices in India are tax-inclusive, so proceeds ≈ price ÷ 1.18 (GST) × 0.85 (15% commission, Small Business Program) [VERIFY both]; Coach Call ≈ 4 turns/min, user speaks 30 s/min, agent 25 s/min, ~7k mostly-cached tokens re-read per turn (≤ 2.5k context pack + accumulated conversation; see VOICE_ENGINE §3.2 and §3.4).

**Voice cost per conversation minute (estimate):**

| Stack | Calculation | ≈ US$/min | ≈ ₹/min |
|---|---|---|---|
| gpt-realtime-2.1-mini | 300 in × $10/M + 500 out × $20/M + 28k cached × $0.30/M + ~$0.005 media infra | 0.026 | 2.3 |
| gpt-realtime-2.1 | 300 × $32/M + 500 × $64/M + 28k × $0.40/M + ~$0.005 | 0.058 | 5.1 |
| Gym Mode cascade | Sarvam STT ₹0.5/min of speech; templated/cached TTS phrases; short LLM turns | — | ≈ 1–2 per workout |

**Monthly contribution per paying user (estimate):**

| Line (₹) | Pro ₹399 | Elite ₹699 |
|---|---|---|
| Proceeds after GST + 15% | 287 | 504 |
| Live voice (30 / 60 min, mini) | −69 | −138 |
| Gym Mode (16 workouts) | −32 | −32 |
| Text coaching + memory extraction | −20 | −25 |
| Food scans (≈30) | −30 | −30 |
| Body scans (1/mo, R3) | — | −40 [VERIFY vendor/GPU] |
| Infra, storage, monitoring | −15 | −20 |
| **Contribution** | **≈ 121 (42%)** | **≈ 219 (43%)** |

If benchmarks force the flagship realtime model, Pro contribution falls to ≈ ₹37 (13%) at 30 minutes — then cut Pro to 15 live minutes or raise price. Free users must cost < ₹10/month (no live voice beyond trial; on-device first).

---

## 7. Budget (preliminary, external spend excluding founder time)

| Item | Lean (₹) | Fuller (₹) |
|---|---|---|
| Apple developer, domains, tooling | 15k | 25k |
| Cloud + AI usage through R1 beta | 60k | 1.5L |
| Contract designer (design system, key screens) | 60k | 2L |
| Strength coach + dietitian rule reviews | 50k | 1.5L |
| Privacy counsel (DPDP/SPDI, ODbL, ToS) | 50k | 1.5L |
| Food data collection (weighed meals, R2–R3) | 0 (defer) | 2L+ |
| Body-scan vendor pilot / GPU | 25k | 1L+ [VERIFY quote] |
| **Total to R2** | **≈ ₹2.6L** | **≈ ₹10L+** |

These are planning ranges, not quotations. Reconcile before committing capital.

---

## 8. Team and reviews

- Founder: product, engineering lead, agent/voice.
- Contract: designer (R1), iOS audio specialist for 2 weeks (R1 M4) [optional], strength coach (rules + exercise cues), registered dietitian (targets, Indian portions), privacy counsel.
- Every training/nutrition rule set ships with a signed reviewer record (`ruleset_versions.reviewed_by`).
