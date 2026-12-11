# AGENT_ARCHITECTURE.md — Tools, Autonomy & Background Responsibilities

> **Status:** v1.0 · 2026-12-08 · Implements FR-AGT-*, FR-ACC-* · Tables in DATABASE_SCHEMA §2, §6, §7
> One primary agent per user. Specialized work is done by **deterministic services exposed as tools**, not by a swarm of LLM agents [APPROVED].

---

## 1. Runtime

```
Input (text | Coach Call turn | Gym Mode segment | scheduled trigger | event)
  → Session state load (conversation, workout state, pending approvals)
  → Context pack (MEMORY_ENGINE §6)
  → LLM step (structured: reply text and/or tool calls)
  → Tool gateway: authN → authZ (scope + consent + tier) → schema validation → domain validation
                  → idempotency check → execute → verify → audit
  → Result back to LLM (loop ≤ 6 tool steps per turn; voice ≤ 3 before speaking)
  → Response + cards (proposals/approvals) + memory candidates (async)
```

- **Typed state machine** per turn: `received → planning → awaiting_tool → awaiting_approval → responding → done | failed`.
- The LLM never writes to the database; only tools do [APPROVED].
- Model, prompt and tool-schema versions are recorded on every `tool_executions` row.
- Timeouts: tool p95 budgets (read ≤ 300 ms, write ≤ 800 ms, engine ≤ 2 s); voice speaks a short status line if > 700 ms.

---

## 2. Risk tiers and approvals

| Tier | Meaning | Examples | Execution |
|---|---|---|---|
| T0 | Read-only | get_today_workout, retrieve_memory | Auto |
| T1 | Low-risk, reversible, within existing authorization | log_exercise_set (user-dictated), schedule_reminder inside an authorized responsibility, generate_weekly_review | Auto; shown in activity feed; undo where possible |
| T2 | Significant | calorie target change > 100 kcal, program change, new recurring call schedule, adding a safety constraint, sharing data, confirming an inferred memory | Requires explicit approval (voice "yes, do it" or tap) on a specific proposal ID |
| T3 | User-only | delete account, export data to third party, change consent, subscribe/cancel | Agent can only open the right screen |

Rules:
- Consent (D-013): no tool writes consent. The agent may only open the consent screen; changes come from the user through `POST /v1/consents` with source `onboarding`, `settings` or `in_context` (`voice` is refused until spoken consent is designed). Features check consent with `app.consent.service.require_consent(conn, user_id, *purposes)`, an exact-match code path. They call it inside the transaction that does the protected write, which holds the user's consent lock shared until commit. Tools with external side effects (calls, notifications, provider calls) re-check consent immediately before each dispatch and never cache the result.
- Tier is fixed per tool in code (`ToolSpec.tier`), never by prompt. Some tools escalate dynamically (e.g., `adapt_workout` is T1 for a same-day swap, T2 for a multi-week change) via code-level predicates.
- Approvals bind to an immutable `action_approvals` row containing the exact proposed payload hash; changed payload → new approval.
- Voice approvals require an affirmative utterance after the proposal is fully stated; barge-in during the proposal invalidates it.
- Approvals expire (default 24 h; in-call proposals at call end).

---

## 3. Tool registry (canonical names)

`R` = release. All tools: strict Pydantic input/output schemas, `user_id` taken from the authenticated session (never from model arguments), idempotency key for writes, audit event.

### 3.1 Memory & profile
| Tool | Tier | R | Purpose |
|---|---|---|---|
| get_user_context | T0 | R1 | Compact profile + constraints + modes |
| retrieve_memory | T0 | R1 | Filtered/semantic recall (MEMORY_ENGINE §6) |
| propose_memory_update | T1 | R1 | Create memory candidate (auto-store or confirm per policy) |
| confirm_memory_update | T2 | R1 | User-confirmed store of a candidate |
| delete_memory | T2 | R1 | Delete a fact at user request |
| update_preferences | T1/T2 | R1 | Coaching style, units, reminders (T2 if it adds contact channels) |
| update_goal | T2 | R1 | Change primary goal |

### 3.2 Training
| Tool | Tier | R |
|---|---|---|
| get_today_workout | T0 | R1 |
| get_exercise_history | T0 | R1 |
| generate_training_plan | T2 | R1 |
| adapt_workout | T1/T2 | R1 |
| log_exercise_set | T1 | R1 |
| record_exercise_feedback | T1 | R1 |
| calculate_progression | T0 | R1 |
| suggest_exercise_swap | T0 | R1 |
| change_session_duration | T1 | R1 |
| estimate_session_duration | T0 | R1 |
| reschedule_workout | T2 | R1 |
| review_training_progress | T0 | R2 |

### 3.3 Nutrition & food
| Tool | Tier | R |
|---|---|---|
| search_food_database | T0 | R1 |
| calculate_meal_nutrition | T0 | R1 |
| log_meal | T1 | R1 |
| correct_meal | T1 | R1 |
| calculate_remaining_targets | T0 | R1 |
| update_nutrition_targets | T1/T2 | R2 |
| analyze_food_photo | T0 | R2 |
| identify_packaged_food | T0 | R2 |
| retrieve_personal_recipe | T0 | R2 |
| save_personal_recipe | T2 | R2 |
| generate_meal_plan | T2 | R2 |
| generate_grocery_list | T1 | R3 |

### 3.4 Physique
| Tool | Tier | R |
|---|---|---|
| create_physique_checkin | T1 | R2 |
| retrieve_body_measurements | T0 | R2 |
| compare_progress | T0 | R2 |
| request_body_reconstruction | T2 | R3 |
| generate_goal_scenario | T1 | R3 |

### 3.5 Recovery & lifestyle
| Tool | Tier | R |
|---|---|---|
| retrieve_recovery_context | T0 | R2 |
| record_recovery_feedback | T1 | R2 |
| assess_training_readiness | T0 | R2 |
| retrieve_schedule | T0 | R1 |
| update_availability | T1 | R1 |
| activate_temporary_mode | T2 | R1 |

### 3.6 Accountability & responsibilities
| Tool | Tier | R |
|---|---|---|
| schedule_reminder | T1 (within authorized responsibility) / T2 (new) | R1 |
| snooze_reminder | T1 | R1 |
| schedule_alarm | T2 | R2 (client executes via AlarmKit) |
| schedule_authorized_call | T2 | R2 |
| cancel_scheduled_contact | T1 | R1 |
| create_responsibility | T2 | R1 |
| update_responsibility | T2 | R1 |
| pause_responsibility | T1 | R1 |
| delete_responsibility | T1 | R1 |
| retrieve_responsibility_status | T0 | R1 |
| generate_weekly_review | T1 | R2 |

### 3.7 Explainability
| Tool | Tier | R |
|---|---|---|
| explain_decision | T0 | R1 |
| undo_action | T1 | R1 |

**Legacy aliases.** Every tool named in the original master context is covered — nothing approved was dropped. Names that changed map as follows:

| Original name(s) | Canonical tool(s) |
|---|---|
| save_memory, update_memory | propose_memory_update (+ confirm_memory_update) |
| retrieve_relevant_events | retrieve_memory (event filter) |
| adapt_training_plan | adapt_workout |
| review_training_history | review_training_progress, get_exercise_history |
| schedule_workout | reschedule_workout (new or moved sessions), generate_training_plan |
| calculate_nutrition | calculate_meal_nutrition |
| update_meal | correct_meal |
| retrieve_food_record | search_food_database |
| calculate_remaining_macros | calculate_remaining_targets |
| optimize_meal_plan, optimize_food_budget | generate_meal_plan (budget objective) |
| create_body_scan | create_physique_checkin + request_body_reconstruction |
| retrieve_scan_history | retrieve_body_measurements |
| compare_measurements | compare_progress |
| generate_progress_report | generate_weekly_review (+ compare_progress) |
| generate_illustrative_goal_scenario | generate_goal_scenario |
| retrieve_recovery_signals | retrieve_recovery_context |
| review_training_load, generate_recovery_guidance | assess_training_readiness |
| propose_recovery_adjustment | adapt_workout (reason = recovery) |
| create_alarm, update_alarm | schedule_alarm |
| cancel_alarm, cancel_call, cancel_voice_call | cancel_scheduled_contact |
| schedule_voice_call | schedule_authorized_call |
| review_responsibility_status | retrieve_responsibility_status |

### 3.8 Example tool spec
```python
class LogExerciseSetIn(BaseModel):
    workout_session_id: UUID
    exercise_id: str
    equipment_item_id: UUID | None
    set_index: conint(ge=1, le=20)
    set_type: Literal["warmup", "working", "backoff"] = "working"
    load_value: confloat(ge=0, le=500) | None      # None = bodyweight
    load_unit: Literal["kg", "lb"] = "kg"
    load_mode: Literal["per_side", "total", "stack", "bodyweight", "band"]
    reps: conint(ge=0, le=100)
    rir: confloat(ge=0, le=10) | None
    rpe: confloat(ge=1, le=10) | None
    discomfort: Literal["none", "mild", "pain"] = "none"
    source: Literal["tap", "voice", "chat"]
    client_mutation_id: UUID                         # idempotency

class LogExerciseSetOut(BaseModel):
    status: Literal["succeeded", "duplicate", "rejected"]
    set_log_id: UUID | None
    next_set_suggestion: NextSetSuggestion | None
    reason: str | None
```
Domain validation examples: load ≤ 2× user's best on this exercise+equipment unless confirmed; reps 0 → "failed set"; `pain` → triggers TRAINER_ENGINE §7 flow and blocks `next_set_suggestion` loading.

---

## 4. Autonomy levels [APPROVED]

| Level | Behaviour | Release |
|---|---|---|
| L1 Reactive | Responds to requests | R1 |
| L2 Proactive | Briefings, reminders, suggestions within notification limits | R1 |
| L3 Manager | Executes delegated, well-defined recurring responsibilities (T1 auto, T2 queued for approval) | R1 (limited set) / R2 |
| L4 Adaptive | Longitudinal analysis proposing improvements (always T2) | R3 |

User-level setting: "Ask me first for everything" forces all writes except set/meal logs to T2.

---

## 5. Background responsibilities

### 5.1 Model
Fields [APPROVED]: id, user_id, objective (natural language), action_type, trigger (`schedule` RRULE or `event` type), timezone, conditions, allowed_tools, required_permissions, max_contacts_per_day/week, next_run_at, last_status, expires_at / review_at, paused, history (runs table).

### 5.2 Built-in action types (R1–R2)
`pre_workout_reminder` · `missed_workout_followup` · `morning_briefing` · `weekly_review` · `block_reassessment` · `meal_log_nudge` · `physique_checkin_reminder` · `temporary_mode_expiry` · `grocery_list` (R3) · `recovery_checkin` (R2).
Free-form delegations are mapped to one of these (or rejected with an explanation) — no arbitrary code paths.

### 5.3 Execution
1. Dispatcher selects due responsibilities (`FOR UPDATE SKIP LOCKED`).
2. Pre-checks: not paused/expired; consent; quiet hours; contact caps; entitlement; dedupe key `{responsibility_id}:{occurrence}`.
3. Run handler (deterministic first; LLM only for wording) → outputs: notification, approval card, VoIP call request, or silent update.
4. Record `responsibility_runs` row (status, outputs, errors); compute next run (RRULE in user TZ).
5. Retries: transient failure → exponential backoff (3 attempts, ≤ 15 min); never retry user-facing contact after the event window.
6. Reconciliation job (every 15 min + on schedule changes): ensures reminders/alarms/calls match the current plan; cancels orphans.

### 5.4 Contact policy defaults [PROPOSED]
≤ 3 proactive notifications/day, ≤ 1 VoIP call/day, ≤ 4 calls/week, quiet hours 22:00–07:00 local unless user changes; one follow-up max per event; auto-reduce when 3 consecutive contacts are ignored.

---

## 6. Proactive messaging style
Helpful, specific, short; references real data; never guilt/fear; always offers an easy "not today". Example: "Your upper-body session is at 7. Still on? I can shorten it to 40 minutes if work runs late."

---

## 7. Security of the agent
- **Prompt injection:** all user content, food-label text, imported files, retrieved web/evidence text are data. System instructions are not overridable; tool calls are validated server-side regardless of model reasoning. Retrieved documents are wrapped with provenance and cannot trigger T2/T3 tools without user approval.
- **Cross-user isolation:** `user_id` from session only; Postgres RLS (DATABASE_SCHEMA §9) as a second wall.
- **Output filtering:** medical-claim and unsafe-advice classifiers on outgoing text (rules + model); blocked → safe fallback.
- **Rate limits:** per tool per user; anomaly alerts (e.g., > 50 writes/minute).
- **Kill switch:** per tool and global feature flags.

---

## 8. Failure handling (user-facing)
| Failure | Behaviour |
|---|---|
| Tool error | Say plainly it didn't work; offer retry or manual path; never imply success |
| Partial success | State exactly what succeeded and what didn't |
| Offline | Queue T1 logs locally; tell the user it'll sync; no T2 actions offline |
| Provider outage | Fallback model/provider; voice → text with notice |
| Ambiguity | One clarifying question; otherwise propose with explicit assumption |

---

## 9. Decision records (explainability) [APPROVED]
`coach_decisions`: decision_id, user_id, category, proposed_action (JSON), previous_state, proposed_state, inputs (set/meal/check-in IDs), memory_fact_ids, constraints_applied, ruleset_version, model_version, confidence, approval_required, approval_id, execution_status, user_feedback, outcome_ref, created_at. `explain_decision` renders only from these fields; if missing: "I don't have a record of why that changed."
