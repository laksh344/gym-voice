# MEMORY_ENGINE.md — Personal Fitness Graph (PFG)

> **Status:** v1.0 · 2026-12-08 · Implements FR-MEM-* · Tables in DATABASE_SCHEMA §3
> The PFG is a record of **stated facts, observations, estimates and derived patterns** — not a clinical digital twin.

---

## 1. Design goals

1. Users never repeat their goals, schedule, diet, limits or lift history.
2. Memory **changes decisions** (plans, targets, reminders), not just chat tone.
3. Temporal truth: "now", "this week" and "used to" are different facts.
4. Safety-critical facts are exact and deterministic.
5. Users can see, correct and delete everything; deletion propagates.
6. Cheap to retrieve: send the model only what this turn needs.

---

## 2. Storage model (canonical in Postgres)

| Layer | Table(s) | Holds |
|---|---|---|
| Events (append-only evidence) | `memory_events` | Utterances, tool results, logs, check-ins that produced or changed memory (with source pointers) |
| Facts (current + historical) | `memory_facts`, `memory_revisions` | Typed subject–predicate–value facts with validity windows and status |
| Safety constraints | `safety_constraints` | Allergies, intolerances, diet exclusions, movement restrictions — exact, confirmed |
| Embeddings | `memory_embeddings` | pgvector embeddings of fact text for semantic recall (never for safety) |
| Summaries | `conversation_summaries` | Rolling per-conversation summaries; weekly "user digest" |
| Structured domains | training, nutrition, schedule tables | Performance memory lives in its domain tables, queried directly |

Graph relationships are represented relationally (`subject_type/subject_id`, foreign keys, `evidence_event_ids`, `derived_from_fact_ids`). Neo4j/Graphiti are [RESEARCH] only if traversal queries become a bottleneck.

---

## 3. Memory types and fact schema

| Type | Example | Default validity |
|---|---|---|
| semantic | "Trains at a commercial gym in Madhapur" | until superseded |
| preference | "Dislikes Bulgarian split squats" | until superseded |
| temporal | "Morning shift until 2026-12-14" | explicit end required |
| episodic | "Felt shoulder discomfort on OHP on 2026-12-03" | permanent record, decays in relevance |
| performance | lifts, sets, intake (domain tables) | permanent |
| procedural | "Logs breakfast after gym" | until contradicted |
| derived | "Adherence higher for 7 PM sessions (n=12)" | recomputed; expires if evidence lapses |
| conversational | recent-turn context | session / summary |
| safety_critical | "Peanut allergy (confirmed)" | until user removes |
| responsibility | delegated jobs | per responsibility |

`performance` memory lives in the training/nutrition tables and `conversational` memory in conversations/summaries; neither is stored as `memory_facts` rows (the schema's `memory_type` CHECK lists only the fact-backed types).

**Fact fields (Pydantic `MemoryFact`):**
`id, user_id, category, memory_type, subject_type, subject_id?, predicate, value (JSONB, typed by predicate registry), value_text (human-readable), source (user_statement|tool_result|onboarding|inference|import), source_event_id, confidence (0–1), confirmation (confirmed|unconfirmed|rejected), is_inferred, sensitivity (normal|health|sensitive), consent_scope, valid_from, valid_until?, status (active|expired|superseded|disputed|deleted), superseded_by?, evidence_event_ids[], retrieval_eligible, retention_policy, created_at, updated_at, version`.

**Predicate registry** (code, versioned): every predicate declares value schema, type, sensitivity, whether it can be inferred, whether confirmation is required, and conflict policy. Examples: `diet.pattern` (enum, confirm), `schedule.training_window` (time range), `exercise.preference` (exercise_id + like/dislike), `limitation.movement` (pattern + severity + reported_at; **goes to safety_constraints when confirmed**), `food.allergy` (allergen code; safety), `equipment.has` (equipment_id + profile_id).

---

## 4. Conflict resolution

| Situation | Rule |
|---|---|
| New stable preference contradicts old ("from now on, vegetarian") | Old fact → `superseded`, `valid_until = now`; new fact active; revision row records both. If it touches a safety filter (diet pattern), ask a one-line confirmation. |
| Temporary circumstance ("morning shifts this week") | New `temporal` fact with `valid_until`; base schedule untouched; automatic restore at expiry (job), user notified. |
| One-off discomfort ("shoulder hurt today") | `episodic` event + **temporary** movement caution (default 14 days or until a pain-free exposure); never labelled an injury; asks to confirm a longer restriction if repeated ≥ 2 times in 14 days. |
| Inference vs confirmed constraint | Confirmed constraint always wins. Inference can propose, never override. |
| Low-confidence extraction (< 0.6) | Stored `unconfirmed`, not used for decisions until confirmed or corroborated. |
| User correction | Corrected fact replaces, `source=user_statement`, confidence 1.0; downstream decisions that used the wrong fact are flagged for re-evaluation. |
| Disputed (contradictory evidence, no resolution) | `disputed`; agent asks at next natural moment; excluded from decisions. |

Safety rule: **semantic similarity never decides a safety exclusion.** Allergen/exclusion checks run as exact code against `safety_constraints` + food ingredient/allergen tags.

---

## 5. Write path (extraction)

1. Trigger: end of each user turn (text/voice), tool results, onboarding answers, post-call summary.
2. Extractor (LLM, structured output) proposes `MemoryCandidate[]` with predicate, value, confidence, quote span, proposed validity.
3. Validator (code): predicate exists, value schema valid, sensitivity/consent permitted, duplicate/near-duplicate check, conflict policy.
4. Decision:
   - `auto_store` — non-sensitive, explicit user statement, confidence ≥ 0.85.
   - `confirm` — safety-critical, diet pattern, health-related, or 0.6–0.85 → in-chat chip or post-call card "Remember that you're vegetarian now?"
   - `discard` — < 0.6 or disallowed category.
5. Persist fact + event + revision in one transaction; enqueue embedding job; log `memory.created` audit event.
6. Memory off / temporary conversation → steps 2–5 skipped; nothing stored except the session's operational records needed for actions the user explicitly approved.

Health-related details the user volunteers (e.g., a diagnosis) are stored only with `health` consent and only if they change programming (e.g., "avoid high-impact jumping"); the agent never asks for diagnoses.

---

## 6. Read path (retrieval)

Per turn, the context builder assembles a **budgeted pack** (target ≤ 2,500 tokens for voice, ≤ 4,000 for chat):

1. **Always:** agent persona, profile essentials, all active safety constraints (verbatim), active temporary modes.
2. **Task-scoped structured queries:** e.g., for "what should I lift?" → today's plan, last 3 exposures of each planned exercise, active movement cautions, current Gym DNA increments.
3. **Recent events:** last 48 h of relevant events (sleep/soreness check-ins, missed sessions).
4. **Semantic recall:** top-k (k ≤ 8) from `memory_embeddings` filtered by `status=active`, `retrieval_eligible`, consent scope, validity window covering now; re-ranked by `0.5·similarity + 0.2·recency + 0.2·confidence + 0.1·confirmed`.
5. **Compression:** facts rendered as terse lines with IDs: `[m:7f3a] Prefers training ~19:00 (confirmed, 2026-11-02)`.

Every decision record stores the fact IDs it used (`coach_decisions.memory_fact_ids`).

---

## 7. User-controlled memory (My Memory)

- Categories: Profile · Goals · Training preferences · Training history (links) · Nutrition preferences · Personal recipes · Schedule · Recovery notes · Equipment · Accountability · Temporary · Safety.
- Each item: value, source ("You said, 3 Dec, in a call"), confirmed/inferred badge, expiry, "used in" (decisions referencing it), actions: edit, delete, "don't use for recommendations".
- Global toggles: long-term memory on/off; temporary conversation; health data use; sharing with AI providers (minimization mode: sends only derived, non-identifying context).
- "What do you remember about me?" answered from this same data, grouped and concise.

---

## 8. Deletion & retention

| Action | Effect | SLA |
|---|---|---|
| Delete one fact | Fact + revisions → tombstone (no value), embedding deleted, summaries regenerated if they quote it, caches invalidated | ≤ 24 h |
| Delete category | Same, batched | ≤ 24 h |
| Disable memory (withdraw `memory` consent) | Stop use and writes immediately. Then erase facts, revisions, embeddings and summaries, and clear `memory_events.quote` and `payload`, per SECURITY §7.1 (D-016, proposed). A copy is offered first and never delays this. Retrieval is then limited to operational data (plans, logs, schedule) and, while `health_data` consent stands, safety constraints | Stop: immediate; erase: target ≤ 24 h (proposed) |
| Delete account | Full erasure workflow (SECURITY §7) | ≤ 30 days |

Derived memories that depended solely on deleted facts are deleted with them (`evidence_event_ids` / `derived_from_fact_ids` links).

---

## 9. Quality targets (EVALUATION §2)

Correct retrieval ≥ 95% on the memory benchmark; outdated-memory use < 1% on temporal cases; zero safety-constraint violations; deletion propagation verified by automated test on every release.
