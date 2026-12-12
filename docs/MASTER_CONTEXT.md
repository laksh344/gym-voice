# MASTER_CONTEXT.md — Forma (working name)

> **Status:** v1.0 · Source of truth for product intent · Research verified on 2026-12-08
> **Owner:** Founder (Laksh) · **Applies to:** every PRD, TRD, design, schema, plan or line of code generated for this product
> **Companion docs:** PRD.md · TRD.md · VOICE_ENGINE.md · MEMORY_ENGINE.md · FOOD_INTELLIGENCE.md · TRAINER_ENGINE.md · AGENT_ARCHITECTURE.md · DESIGN_SYSTEM.md · DATABASE_SCHEMA.md · SECURITY.md · EVALUATION.md · ROADMAP.md · AGENTS.md

---

## 0. How to read this pack

Every requirement in this pack carries one status label. Never present a lower status as a higher one.

| Label | Meaning |
|---|---|
| **[APPROVED]** | Stated by the founder in the original master context. Cannot be removed silently; change it only through the Decision Log (§9). |
| **[PROPOSED]** | Recommended by the review in this pack. Needs founder sign-off before it binds. Each one says why. |
| **[RESEARCH]** | Worth investigating; no commitment to build. |
| **[DEFERRED]** | Approved in principle, explicitly moved out of the current plan by founder decision. |
| **[VERIFY]** | A fact about a vendor, law, price or licence that must be re-checked against the primary source before money or code depends on it. |

Release scopes used everywhere: **R0** Validation · **R1** Closed beta (MVP) · **R2** Public launch (India, iOS) · **R3** Premium physique & expansion · **R4+** Later.

---

## 1. Product in one paragraph

Forma is an **agent-native personal fitness intelligence app** for iPhone. Every user gets one persistent AI coach with a name, a consistent voice and long-term memory. The coach talks naturally in English, Hindi and Hinglish, remembers the user's goals, schedule, food and lifts, executes approved actions through validated tools (log sets, reschedule workouts, adjust targets, set alarms, place an authorized call), works on scheduled responsibilities while the app is closed, and adapts the plan from observed outcomes. **Language models converse, extract and explain; deterministic engines calculate, constrain and validate.**

**Brand promise [APPROVED]:** *An AI personal trainer that remembers you, talks to you naturally, works for you and adapts as you evolve.*

**Positioning [APPROVED, wording PROPOSED]:** Internally: "the ChatGPT Dots of fitness." Externally, do **not** use OpenAI's product name in marketing; say *"a personal AI coach that remembers you and works for you."* [PROPOSED — avoids trademark and platform-dependency messaging.]

**Central question the system answers [APPROVED]:** *What is the most appropriate next action for this particular person, given their goals, preferences, history, evidence and current circumstances?*

**Philosophy [APPROVED]:** Learn → Remember → Reason → Act → Observe → Adapt.

---

## 2. Who it is for

**Initial ideal customer [APPROVED]:** Indian iPhone user, 18–35, trains in a gym regularly, wants structured physical improvement, cannot afford or does not want a full-time personal trainer. Includes PG/hostel residents, students, young professionals, natural lifters, recomposition and lean-gain seekers.

**Hard constraints [APPROVED]:** adults 18+ only at launch; India-first, global-ready architecture (currencies, languages, food databases, regional diets).

**Market reality (verified 2026-12-08):**
- Apple held ~10% of Indian smartphone shipments in Q2 2026 and ~29% of value in 2025. iOS-only is a small but high-paying segment; Android is evaluated after product–market fit. [VERIFY quarterly]
- HealthifyMe (Ria Voice, built on OpenAI's Realtime API; ~45M users) is the strongest Indian competitor in voice + food. Forma must win on **training-first coaching, memory that visibly changes decisions, and in-gym hands-free use**, not on nutrition breadth.
- OpenAI "dots" (launched 2026-09-29, ChatGPT Pro and above) proves the interaction model and is a platform risk: OpenAI has previewed "specialist dots."

---

## 3. Product pillars and their status

| # | Pillar | Status | First release |
|---|---|---|---|
| 1 | Persistent memory (Personal Fitness Graph) | [APPROVED] | R1 |
| 2 | Real-time voice (full-duplex, interruptible, Hinglish) | [APPROVED] | R1 (Coach Call), R2 (Gym Mode, incoming VoIP calls) |
| 3 | Adaptive training engine (set-level) | [APPROVED] | R1 |
| 4 | Nutrition & metabolic engine (adaptive expenditure) | [APPROVED] | R1 manual/voice logging; R2 adaptive TDEE |
| 5 | Food recognition from photos | [APPROVED] | R2 (Quick Scan), R3 (Precision/Depth) |
| 6 | Recovery intelligence | [APPROVED] | R2 (rules + subjective check-ins), R3 (HealthKit baselines) |
| 7 | Lifestyle & scheduling intelligence | [APPROVED] | R1 (schedule, temporary modes), R2 (adherence patterns) |
| 8 | Gym equipment profiles ("Gym DNA") | [APPROVED] | R1 (manual), R4 (photo inventory) |
| 9 | Budget & grocery intelligence | [APPROVED] | R2 (budget-aware suggestions), R3 (grocery lists) |
| 10 | Accountability: reminders, alarms, calls | [APPROVED] | R1 notifications; R2 AlarmKit + VoIP calls; PSTN [DEFERRED] |
| 11 | Evidence & safety intelligence | [APPROVED] | R1 (rules), R2 (curated RAG) |
| 12 | 3D physique studio (body scan) | [APPROVED, kept by founder 2026-12-08] | R2 photo timeline + manual measurements; R3 3D scan |
| 13 | Interactive 3D exercise animations | **[DEFERRED by founder 2026-12-08]** | Not planned. 2D licensed art only. |

---

## 4. Non-negotiable principles [APPROVED]

1. Agent-native, not chatbot-centric. The coach executes approved actions through tools; it never claims success before the backend confirms.
2. Voice-first, fully usable by text. Voice is natural, interruptible and responsive — not text-to-speech bolted onto chat.
3. Memory changes decisions. Remembered facts must influence plans, and users can see, correct and delete them.
4. Deterministic numbers. Calories, macros, loads, schedules, allergy filtering and permissions come from validated code and verified data — never invented by an LLM.
5. Transparent and explainable. Every significant change has a decision record grounded in real inputs.
6. Privacy-first. No raw audio retained by default; health data never used for ads; deletion propagates.
7. Safe and humble. No diagnoses, no guaranteed outcomes, no extreme deficits, no training through pain, no shame or guilt.
8. Offline-capable on the gym floor.
9. Premium, calm, Apple-native design (Binsoo-inspired, original assets).
10. Financially sustainable. No unlimited expensive features without demonstrated unit economics.

---

## 5. Key changes introduced by this review

| ID | Change | Status | Why |
|---|---|---|---|
| CH-01 | 3D exercise animation removed from plan; GymMane-derived 2D art only | [DEFERRED] by founder | Founder decision 2026-12-08. |
| CH-02 | Minimum iOS raised from 18 to **26.0** | [APPROVED — D-008] | AlarmKit and SpeechAnalyzer are iOS 26+; iOS 26 reached ~79% of all active iPhones by June 2026 and iOS 27 shipped in Sept 2026. Launch is 2027. Supporting iOS 18 doubles alarm/speech code paths for a shrinking base. Fallback if rejected: iOS 18 target with `if #available(iOS 26, *)` gates (TRD §3.2). |
| CH-03 | Two voice modes: **Coach Call** (full-duplex speech-to-speech) and **Gym Mode** (hands-free, on-device VAD-gated, cascaded STT→LLM→TTS) | [APPROVED — D-009] | A 60-minute open-mic realtime session costs far more than a subscription can carry; per-minute realtime products bill silence too. Gym Mode keeps hands-free in-ear coaching while paying only for speech. |
| CH-04 | PSTN (real phone-number) calls moved to [DEFERRED]; VoIP calls via CallKit/PushKit in R2 | [PROPOSED] | TRAI's Sept 2026 amendment brings synthetic-voice/robocalls into the commercial-communication framework; VoIP is cheaper and better quality. |
| CH-05 | Food data licensing gate: IFCT 2017 needs NIN's prior written permission for use in an electronic product; Open Food Facts is ODbL share-alike | [APPROVED requirement, PROPOSED actions] | Verified licence terms (§10). R0 must request NIN permission and get counsel on ODbL boundaries. |
| CH-06 | Protein guidance reconciles sports-science evidence (~1.6 g/kg plateau) with ICMR-NIN 2024 caution on supplements | [PROPOSED] | Whole-food-first; never push supplements; target range bounded (TRAINER/FOOD docs). |
| CH-07 | Client never talks to third-party BaaS hostnames directly; all traffic via Forma's own API domain | [PROPOSED] | Supabase domains were ISP-blocked in India in Feb 2026 under IT Act s.69A before access was restored. |
| CH-08 | Accent colours get text-safe "ink" variants | [APPROVED — D-015] | Approved accents fail WCAG AA as text (DESIGN_SYSTEM §2.2). `inkAzure` and `inkMint` fail on `surfaceMuted` and are restricted there. |
| CH-09 | Live-voice minutes are capped per plan | [PROPOSED] | Unit economics (ROADMAP §6). |

---

## 6. Scope by release (summary — detail in ROADMAP.md)

- **R0 Validation (4–6 weeks):** 20-person gym pilot in Hyderabad with a rough voice logger; voice provider benchmark; licence requests (NIN/IFCT, GymMane art audit); interviews; pricing test. Kill criteria in ROADMAP §2.
- **R1 Closed beta (MVP):** onboarding by voice/text, Coach home, Coach Call, memory + My Memory, training engine with set logging (offline), Gym DNA (manual), schedule + temporary modes, push reminders, manual/voice food logging with Indian food DB, decision records, consent and deletion.
- **R2 Public launch:** Gym Mode voice, AlarmKit alarms, incoming VoIP accountability calls, adaptive TDEE, Quick Scan food photos, personal recipes, recovery check-ins, Polaroid photo timeline + manual measurements, weekly reviews, StoreKit subscriptions.
- **R3 Premium:** 3D body scan (vendor or in-house), Ghost comparison, illustrative goal scenarios, Precision food scan, HealthKit recovery baselines, grocery lists, Apple Watch.
- **R4+:** camera form feedback [RESEARCH], equipment photo inventory, PSTN calls [DEFERRED], Android, more Indian languages.

---

## 7. What the agent must never do [APPROVED]

- Claim to be human, a physician, dietitian or certified trainer.
- Diagnose injuries, illnesses or psychological states — including from voice tone, photos or logs.
- Recommend medication changes, extreme calorie restriction, unsafe fat-loss rates or training through pain.
- Promise a physical outcome by a date; present illustrative goal visuals as predictions.
- Invent nutrition values, workout history, decision reasons or competitor capabilities.
- Act outside granted permissions; call anyone except the verified user; call again after a decline.
- Keep the microphone open outside an authorized session.
- Use guilt, fear, humiliation or manipulative urgency.

---

## 8. Glossary

| Term | Meaning |
|---|---|
| PFG | Personal Fitness Graph — typed, temporal store of facts, events and constraints about a user (MEMORY_ENGINE.md). |
| Safety constraint | A confirmed allergy, dietary exclusion, or movement restriction stored deterministically, never retrieved by similarity search alone. |
| Responsibility | A delegated, scheduled or event-driven job the agent runs on the user's behalf (AGENT_ARCHITECTURE.md §5). |
| Decision record | Immutable log of a significant recommendation: inputs, rules, versions, approval, outcome. |
| Coach Call | Full-duplex speech-to-speech conversation (VOICE_ENGINE.md §3). |
| Gym Mode | Hands-free, VAD-gated, cascaded voice for in-workout logging (VOICE_ENGINE.md §4). |
| RIR / RPE | Reps in reserve / rating of perceived exertion. |
| TDEE | Total daily energy expenditure (estimated). |
| Gym DNA | A user's equipment profile(s) per training location. |
| Food Fingerprint | Personal recurring recipe memory. |

---

## 9. Decision log

| # | Date | Decision | Status | Owner |
|---|---|---|---|---|
| D-001 | 2026-12-08 | Keep 3D body scan in plan | Approved | Founder |
| D-002 | 2026-12-08 | Defer interactive 3D exercise animations | Approved | Founder |
| D-003 | 2026-12-08 | Training-first wedge; HealthifyMe treated as primary Indian competitor | Proposed | Review |
| D-004 | 2026-12-08 | Minimum iOS 26.0 (CH-02) | Proposed | Founder to decide |
| D-005 | 2026-12-08 | Coach Call vs Gym Mode split (CH-03) | Proposed | Founder to decide |
| D-006 | 2026-12-08 | PSTN calls deferred (CH-04) | Proposed | Founder to decide |
| D-007 | 2026-12-08 | Monthly live-voice caps per plan (CH-09) | Proposed | Founder to decide |
| D-008 | 2026-12-09 | Approve D-004: minimum iOS 26.0 (CH-02, ADR-001); no iOS 18 fallback paths | Approved | Founder |
| D-009 | 2026-12-09 | Approve D-005: separate Coach Call and Gym Mode voice modes (CH-03); R0 voice benchmark tests stacks per mode. Voice caps stay open under D-007 | Approved | Founder |
| D-010 | 2026-12-09 | Pre-auth lookups (sign-in, refresh, rate limits) run as the narrow NOLOGIN role `forma_auth`, never BYPASSRLS; the API logs in as `forma_api` (NOINHERIT, member of `forma_app` and `forma_auth`), provisioned outside migrations (DATABASE_SCHEMA §13) | Approved | Founder |
| D-011 | 2026-12-09 | Auth rate limits use fixed-window counters in the shared Postgres database (HMAC-keyed buckets, no raw IPs or Apple IDs), so limits hold across API instances without Redis | Approved | Founder (auth plan rev. 2) |
| D-012 | 2026-12-09 | Refresh tokens are HMAC-derived from family, generation and the request's Idempotency-Key, so a lost-response retry gets the same token within 48 h while only hashes are stored; any other reuse revokes the family | Approved | Founder (auth plan rev. 2) |
| D-013 | 2026-12-11 | Consent is a supersede chain on `consent_records` (the open row is the current decision; history is never edited or deleted by the app). Dependent purposes need their parent and are withdrawn with it. `source = 'voice'` is refused until spoken consent is designed (changing consent is T3). Notices are versioned and hash-pinned; drafts are written by engineering and production refuses to start while any current notice is a draft | Approved | Founder (audit/consent plan) |
| D-014 | 2026-12-11 | Audit inserts are scoped per role (`forma_app`: only the session's user; `forma_auth`: only `auth.*`), and audit metadata is typed per action with free-text fields refused. The 24-month retention job is deferred to the M6 scheduler | Approved | Founder (audit/consent plan) |
| D-015 | 2026-12-12 | Approve CH-08: text-safe ink tokens `inkAzure #1F6FD1`, `inkSaffron #8A6100`, `inkMint #1E7F3B`, `inkCoral #B9452F`, `inkTertiary #5B6270` (DESIGN_SYSTEM §2.2). All pass 4.5:1 for normal text on `surfaceCard` and `canvasPrimary`; `inkAzure` and `inkMint` must not be used for normal-size text on `surfaceMuted` (use `inkPrimary` or `inkTertiary`). Ratios assume opaque colours on those exact backgrounds; the design-system package must test every permitted pair | Approved | Founder |
| D-016 | 2026-12-12 | Erasure on consent withdrawal (design in SECURITY §7.1). Withdrawing a purpose stops its use at once: the next `require_consent` check fails. Data held under the purpose is then erased or redacted per purpose, copies included, with a target of 24 hours in Forma's own stores. Other devices erase their copies when they next connect. Processors are asked to erase, and their confirmation is tracked in `deletion_requests.steps`. Backups expire within 35 days. A copy of the purpose's data is offered before withdrawal and never delays it. Withdrawing `health_data` erases safety constraints (allergies, intolerances, movement restrictions) after the user confirms a warning. Calendar, Apple Health, call recording and model improvement notices stay drafts until those features are designed. The 24-hour target and the export offer are Forma policy choices, not statutory deadlines. Legal basis: DPDP Act s.8(7), applying from 13 May 2027 (sources in SECURITY §9); counsel to confirm which records must be kept, including under DPDP Rules r.8(3) | Proposed | Founder to decide; counsel to confirm |

Add new rows; never edit history. A reversed decision gets a new row.

---

## 10. Verification log (checked 2026-12-08)

Facts that other documents rely on. Re-verify anything marked [VERIFY] before committing money or code.

| # | Fact | Source |
|---|---|---|
| V-01 | OpenAI Realtime bills audio as tokens: user audio ≈ 1 token/100 ms (~600/min), assistant audio ≈ 1 token/50 ms (~1,200/min); each response resends the conversation; caching is automatic and best-effort; GPT-Live bills per second for the whole session including silence | https://developers.openai.com/api/docs/guides/realtime-costs |
| V-02 | gpt-realtime-2.1: $32/1M audio-in, $0.40 cached, $64/1M audio-out; mini: $10 / $0.30 / $20; GPT-Live $0.05/session-minute plus backend model [VERIFY] | https://www.forasoft.com/blog/article/openai-realtime-api-pricing ; https://www.developersdigest.tech/voice-agents/openai-realtime |
| V-03 | Realtime from mobile: WebRTC recommended; short-lived client secrets via `POST /v1/realtime/client_secrets`; `semantic_vad` turn detection | https://developers.openai.com/docs/guides/realtime-webrtc ; https://developers.openai.com/api/reference/resources/realtime/subresources/client_secrets/index.md |
| V-04 | LiveKit Agents supports OpenAI Realtime (semantic_vad, interrupt_response) and an audio turn detector usable with realtime models | https://docs.livekit.io/agents/models/realtime/plugins/openai.md ; https://docs.livekit.io/agents/logic-structure/turns/turn-detector/ |
| V-05 | Gemini Live models get discontinued on ~12-month horizons (e.g., gemini-live-2.5-flash-native-audio GA 2025-12-12, discontinuation 2026-12-13) → provider abstraction is mandatory | https://docs.cloud.google.com/vertex-ai/generative-ai/docs/models/gemini/2-5-flash-live-api?hl=pt-br |
| V-06 | Sarvam: streaming STT (Saaras v3, code-mixing) ₹30/hour; Bulbul v3 TTS ₹30/10K chars; sub-250 ms first byte (vendor claim) [VERIFY] | https://sarvam.ai/api-pricing ; https://www.sarvam.ai/speech-to-text |
| V-07 | Cartesia Sonic-3.6 supports Hinglish code-switching in Devanagari or Latin script; vendor-stated sub-90 ms TTS latency | https://cartesia.ai/blog/sonic-3.6/ ; https://www.marktechpost.com/2026/08/18/cartesia-ships-sonic-3-6-a-streaming-tts-model-that-now-leads-both-artificial-analysis-speech-arenas/ |
| V-08 | PushKit VoIP pushes must be reported to CallKit; repeated failures stop VoIP delivery; iOS 26 SDK disabled the last unrestricted entitlement | https://developer.apple.com/documentation/pushkit/pkpushtype/voip.md ; https://developer.apple.com/forums/tags/pushkit?page=3 |
| V-09 | AlarmKit is iOS/iPadOS 26.0+, requires user authorization; developers report late/missed alarms under dense scheduling | https://developer.apple.com/documentation/alarmkit.md ; https://developer.apple.com/forums/thread/825427 |
| V-10 | SpeechAnalyzer/SpeechTranscriber (iOS 26) launched without Hindi; not available on A13 devices | https://blog.addpipe.com/apple-speechanalyzer-api/ ; https://developer.apple.com/forums/thread/806765 |
| V-11 | iOS 26 on ~79% of all iPhones (Apple, 2026-06-07); iOS 27 shipped Sept 2026 | https://www.macobserver.com/news/ios-26-now-runs-on-79-of-all-iphones-as-ios-27-testing-begins/ |
| V-12 | TRAI TCCCPR Third Amendment (notified 2026-09-18): AI/robocalls and synthetic voices are A2P calls; undeclared ones can be treated as spam; 140/1600/1601 series exempt | https://www.careerindia.com/news/trai-anti-spam-rules-2026-compliance-guide-ai-voice-agents-startups-011-65835.html |
| V-13 | DPDP Rules 2025 notified 2025-11-13; consent-manager rule after 12 months; core obligations (notices, security safeguards, breach reporting etc.) from 2027-05-13; SPDI Rules 2011 continue until then | https://www.legal500.com/intelligence/india/privacy/dpdp-act-compliance-mandate ; https://www.scconline.com/blog/?p=371058 |
| V-14 | Apple Guideline 5.1.3: health/fitness data may not be used for advertising or use-based data mining; personal health information may not be stored in iCloud | https://developer.apple.com/forums/thread/669618 ; https://developer.apple.com/forums/thread/838493 |
| V-15 | IFCT 2017 copyright: no part may be stored or reproduced electronically to create a product without NIN's prior written permission | https://nin.res.in/ebooks/IFCT2017.pdf |
| V-16 | INDB: open-access databank of 1,095 raw foods and 1,014 Indian recipes, derived mainly from IFCT 2017 (licence chain to verify) | https://pmc.ncbi.nlm.nih.gov/articles/PMC11277795 |
| V-17 | USDA FoodData Central is public domain (CC0 1.0); citation requested | https://fdc.nal.usda.gov/index.html |
| V-18 | Open Food Facts: ODbL — attribution and share-alike; combined databases must be released as open data; API use = 1 call per real scan | https://support.openfoodfacts.org/help/en-gb/12-api-data-reuse/94-are-there-conditions-to-use-the-api ; https://in-hi.openfoodfacts.org/data |
| V-19 | NIH-led test (2026): four photo calorie apps (incl. Cal AI, MyFitnessPal) underestimated meals by ~250–345 kcal and ~30 g fat | https://www.healthday.com/healthday-tv/nutrition/how-accurate-are-photo-based-calorie-apps-nih-puts-4-to-the-test |
| V-20 | ACSM 2026 resistance-training position stand: individualize; ~10 sets/muscle/week for hypertrophy; train major muscles ≥2×/week; failure and specific equipment not required | https://acsm.org/resistance-training-guidelines-update-2026/ |
| V-21 | Morton et al. 2018 (BJSM): protein beyond ~1.62 g/kg/day gave no further RT-induced gains in fat-free mass | https://pubmed.ncbi.nlm.nih.gov/28698222/ |
| V-22 | ICMR-NIN Dietary Guidelines for Indians 2024 advise against protein supplements for body-mass gain; RDA basis 0.83 g/kg/day | https://www.bloombergquint.com/business/protein-consumption-by-indians-is-more-than-advisable-says-report ; https://www.nin.res.in/dietaryguidelines/pdfjs/locale/DGI24thJune2024fin.pdf |
| V-23 | MacroFactor's expenditure estimate is deterministic: intake minus change in stored energy implied by trend weight | https://help.macrofactorapp.com/dashboard/expenditure |
| V-24 | SAM 3D Body: SAM License, royalty-free commercial use with conditions; MHR body model: Apache-2.0; SMPL is non-commercial without a paid sub-licence | https://huggingface.co/gokayokyay/sam-3d-body ; https://gh.hhj520.top/facebookresearch/MHR/tree/05abf706bbf05d7822bdd017eac01b2755e93977 ; https://dev.to/arkadiuss/a-3d-body-scan-for-nine-cents-without-smpl-4me1 |
| V-25 | Prism Labs offers an iOS SDK and publishes validation studies (circumferences and body fat vs DXA) | https://github.com/prismlabs-tech/prismsdk-ios ; https://validation.prismlabs.tech/publications |
| V-26 | GymMane: app code GPLv3; exercise art from Workout Guide (Bryl Lim) built on Everkinetic, CC BY-SA 4.0 | https://github.com/InlitX/GymMane/blob/main/CREDITS.md |
| V-27 | OpenAI API data is not used for training by default; abuse-monitoring logs up to 30 days; Zero Data Retention requires approval | https://developers.openai.com/api/docs/guides/your-data |
| V-28 | Supabase domains were blocked by Indian ISPs from 2026-02-24 under IT Act s.69A; access later restored | https://supabase.com/blog/navigating-regional-network-blocks ; https://analyticsindiamag.com/ai-news/india-restores-access-to-supabase-after-isp-level-block |
| V-29 | Supabase offers a Mumbai (ap-south-1) region | https://supabase.com/docs/guides/platform/regions |
| V-30 | Apple Vision on-device body pose: 19 keypoints; ~8–12 ms/frame on iPhone 13+ (developer report) — relevant only to future form feedback | https://developer.apple.com/tutorials/data/documentation/vision/detecting-human-body-poses-in-images.md ; https://dev.to/benjamin_pires_59127eddff/on-device-pose-estimation-on-ios-what-actually-works-in-production-not-just-research-papers-48ma |

**Planning assumptions (not facts):** ₹88 = US$1; Apple commission 15% (Small Business Program, enrolment required) [VERIFY]; launch window 2027.

---

## 11. Review & verification record (2026-12-08)

| Check | Result |
|---|---|
| External facts | ~30 claims checked against vendor docs, regulators, Apple docs and peer-reviewed sources on 2026-12-08 (§10). Volatile items marked [VERIFY]. |
| Database DDL | All SQL in DATABASE_SCHEMA executed cleanly on PostgreSQL 16 + pgvector: 63 tables, 50 row-level-security policies. |
| Schema behaviour tests (13) | Pass: cross-user read isolation; cross-user insert blocked by RLS; temporal fact without expiry rejected; unconfirmed allergy rejected; confirmed allergy accepted; T2 tool "succeeded" without approval rejected; PSTN contact rejected; deleted fact with content rejected; audit log append-only; pgvector KNN query; updated_at trigger; approval status/decision-time consistency; nutrition target below 1,200 kcal rejected. |
| Cross-document consistency | All `DOC §n` references resolve to real sections; all 88 requirement IDs, decision/change/verification IDs and ADRs resolve; every table named in prose exists in the schema. |
| Approved-scope coverage | All 78 tool names from the original specs map to 55 canonical tools (AGENT_ARCHITECTURE §3.8); every original database entity is implemented or scheduled (DATABASE_SCHEMA §11). Nothing approved was silently removed; changes are listed in §5. |
| Arithmetic | Voice cost/min, plan contribution margins and budget totals in ROADMAP §6–7 recomputed. |
| Accessibility | WCAG contrast computed for every colour token pair used (DESIGN_SYSTEM §2.2). |
| Not verified | Hands-on competitor testing; real latency/accuracy (needs R0 benchmarks); legal conclusions (need counsel); vendor quotes (Prism Labs, LiveKit, cloud). |

---

## 12. Instructions for future development conversations [APPROVED]

When producing any PRD, TRD, architecture, schema, plan, UI, code or strategy: preserve the agent-first philosophy, Binsoo-inspired design, Dots-like persistent agent, natural real-time voice, personal fitness memory, Indian + international food intelligence, adaptive training, measurement uncertainty, offline workouts, proactive reminders and authorized calls, GymMane licensing, and privacy/safety constraints. Distinguish approved, proposed and research items. Never present planned features as built. Never invent competitor capabilities, API prices, accuracy or licence terms.

*One person. One personal AI agent. One evolving fitness journey.*
