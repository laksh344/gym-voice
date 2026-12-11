# DATABASE_SCHEMA.md — Tables, Relationships & Constraints

> **Status:** v1.0 · 2026-12-08 · PostgreSQL 17 target (DDL also executed successfully on PostgreSQL 16 + pgvector during review) · Implements TRD ADR-003
> All SQL below is one migration (`0001_initial`), concatenated in order, except blocks whose first line is `-- migration: <revision>` (from §13 on), which form that later migration. `scripts/extract_schema_sql.py` generates each migration's SQL from this file. Use it as the reference for Alembic migrations; do not hand-edit production.

## 1. Conventions

- Primary keys: `uuid` via `gen_random_uuid()` (client-generated UUIDv7 accepted where noted). Catalogue tables use stable text slugs.
- Every user-owned row has `user_id uuid NOT NULL` → `users(id) ON DELETE CASCADE` and is protected by **row-level security** (§9).
- Enumerations are `text` + `CHECK` (cheaper migrations than PG enums).
- Times: `timestamptz` (UTC); local schedules carry an IANA `timezone`.
- Money: `numeric(12,2)` + ISO currency.
- Nutrients stored per 100 g on catalogue rows; logs store **snapshots** of computed values (auditability).
- Soft-delete only where history matters (`status`, `deleted_at`); erasure workflows null or remove content (SECURITY §7).
- Embedding dimension is fixed at 1536 here; change by migration when the embedding model changes (re-embed job).

```sql
-- =========================================================
-- 0001_initial — extensions, helpers, governance
-- =========================================================
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE OR REPLACE FUNCTION app_current_user_id() RETURNS uuid
LANGUAGE sql STABLE AS $$
  SELECT NULLIF(current_setting('app.user_id', true), '')::uuid
$$;

CREATE OR REPLACE FUNCTION set_updated_at() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN NEW.updated_at := now(); RETURN NEW; END $$;

CREATE TABLE ruleset_versions (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  domain              text NOT NULL CHECK (domain IN ('training','nutrition','safety','contact_policy','memory')),
  version             text NOT NULL,
  rules               jsonb NOT NULL,
  reviewed_by         text,
  reviewer_credential text,
  reviewed_at         timestamptz,
  effective_from      timestamptz NOT NULL DEFAULT now(),
  created_at          timestamptz NOT NULL DEFAULT now(),
  UNIQUE (domain, version)
);

CREATE TABLE knowledge_sources (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  title          text NOT NULL,
  publisher      text,
  url            text,
  published_on   date,
  evidence_level text CHECK (evidence_level IN ('position_stand','systematic_review','rct','observational','expert_opinion','guideline')),
  licence        text,
  review_date    date,
  status         text NOT NULL DEFAULT 'active' CHECK (status IN ('active','retired')),
  created_at     timestamptz NOT NULL DEFAULT now()
);
```

## 2. Identity, consent, billing, usage

```sql
CREATE TABLE users (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  apple_sub          text UNIQUE NOT NULL,
  email_relay        text,
  status             text NOT NULL DEFAULT 'active' CHECK (status IN ('active','suspended','deleting','deleted')),
  adult_declared_at  timestamptz NOT NULL,           -- 18+ gate (PRD FR-ONB-003)
  locale             text NOT NULL DEFAULT 'en-IN',
  timezone           text NOT NULL DEFAULT 'Asia/Kolkata',
  country_code       char(2) NOT NULL DEFAULT 'IN',
  created_at         timestamptz NOT NULL DEFAULT now(),
  updated_at         timestamptz NOT NULL DEFAULT now(),
  deleted_at         timestamptz
);

CREATE TABLE user_profiles (
  user_id                 uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  display_name            text,
  sex                     text CHECK (sex IN ('male','female','unspecified')),
  birth_year              smallint CHECK (birth_year BETWEEN 1900 AND 2100),
  height_cm               numeric(5,1) CHECK (height_cm BETWEEN 100 AND 250),
  primary_goal            text CHECK (primary_goal IN ('hypertrophy','strength','recomposition','fat_loss','general_fitness','maintenance')),
  experience_level        text CHECK (experience_level IN ('novice','early_intermediate','intermediate','advanced')),
  training_days_per_week  smallint CHECK (training_days_per_week BETWEEN 1 AND 7),
  session_minutes         smallint CHECK (session_minutes BETWEEN 15 AND 180),
  diet_pattern            text CHECK (diet_pattern IN ('vegetarian','eggetarian','non_vegetarian','vegan','jain','custom')),
  kitchen_context         text CHECK (kitchen_context IN ('home','pg','hostel','office','restaurant','no_cook','custom')),
  food_budget_amount      numeric(12,2) CHECK (food_budget_amount >= 0),
  food_budget_currency    char(3) DEFAULT 'INR',
  food_budget_period      text CHECK (food_budget_period IN ('day','week','month')),
  language_pref           text NOT NULL DEFAULT 'en' CHECK (language_pref IN ('en','hi','hinglish')),
  weight_unit             text NOT NULL DEFAULT 'kg' CHECK (weight_unit IN ('kg','lb')),
  hide_weight             boolean NOT NULL DEFAULT false,
  hide_calories           boolean NOT NULL DEFAULT false,
  hide_body_fat           boolean NOT NULL DEFAULT true,
  version                 integer NOT NULL DEFAULT 1,
  updated_at              timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE agent_profiles (
  user_id            uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  agent_name         text NOT NULL DEFAULT 'Coach',
  voice_id           text NOT NULL,
  speaking_rate      numeric(3,2) NOT NULL DEFAULT 1.00 CHECK (speaking_rate BETWEEN 0.80 AND 1.30),
  personality        text NOT NULL DEFAULT 'friendly' CHECK (personality IN ('friendly','scientific','direct','energetic','calm','minimal')),
  explanation_level  text NOT NULL DEFAULT 'standard' CHECK (explanation_level IN ('brief','standard','detailed')),
  proactivity_level  smallint NOT NULL DEFAULT 2 CHECK (proactivity_level BETWEEN 1 AND 4),
  address_as         text,
  ask_first_mode     boolean NOT NULL DEFAULT false,
  updated_at         timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE devices (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id       uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  apns_token    text UNIQUE,
  voip_token    text UNIQUE,
  app_version   text,
  os_version    text,
  push_enabled  boolean NOT NULL DEFAULT false,
  last_seen_at  timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE consent_records (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id         uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  purpose         text NOT NULL CHECK (purpose IN ('memory','health_data','voice_processing','transcript_retention',
                    'cloud_image_processing','physique_photos','notifications','alarms','voip_calls','call_recording',
                    'healthkit','calendar','model_improvement','ai_provider_sharing')),
  granted         boolean NOT NULL,
  notice_version  text NOT NULL,
  source          text NOT NULL CHECK (source IN ('onboarding','settings','in_context','voice')),
  granted_at      timestamptz NOT NULL DEFAULT now(),
  withdrawn_at    timestamptz
);
CREATE UNIQUE INDEX consent_one_open_per_purpose ON consent_records (user_id, purpose) WHERE withdrawn_at IS NULL;

CREATE TABLE subscriptions (
  id                       uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id                  uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  plan                     text NOT NULL CHECK (plan IN ('free','pro','elite')),
  product_id               text,
  original_transaction_id  text UNIQUE,
  status                   text NOT NULL CHECK (status IN ('active','grace','billing_retry','expired','revoked','refunded')),
  environment              text NOT NULL DEFAULT 'production' CHECK (environment IN ('production','sandbox')),
  expires_at               timestamptz,
  updated_at               timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE usage_ledger (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id            uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind               text NOT NULL CHECK (kind IN ('voice_live_seconds','gym_mode_speech_seconds','tts_characters','food_scan',
                       'body_scan','llm_input_tokens','llm_output_tokens','embedding_tokens')),
  quantity           numeric(14,3) NOT NULL CHECK (quantity >= 0),
  provider           text,
  model              text,
  cost_usd_estimate  numeric(12,6),
  period_month       date NOT NULL,
  ref_type           text,
  ref_id             uuid,
  occurred_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX usage_user_period ON usage_ledger (user_id, period_month, kind);
```

## 3. Memory (Personal Fitness Graph)

```sql
CREATE TABLE memory_events (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  event_type   text NOT NULL,
  source_type  text NOT NULL CHECK (source_type IN ('message','voice_session','tool_execution','onboarding','checkin','import','system')),
  source_id    uuid,
  quote        text,                         -- minimal span supporting the memory; nulled on erasure
  payload      jsonb NOT NULL DEFAULT '{}',
  sensitivity  text NOT NULL DEFAULT 'normal' CHECK (sensitivity IN ('normal','health','sensitive')),
  occurred_at  timestamptz NOT NULL DEFAULT now(),
  deleted_at   timestamptz
);
CREATE INDEX memory_events_user_time ON memory_events (user_id, occurred_at DESC);

CREATE TABLE memory_facts (
  id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id                uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  category               text NOT NULL,
  memory_type            text NOT NULL CHECK (memory_type IN ('semantic','preference','temporal','episodic','procedural',
                           'derived','safety_critical','responsibility')),
  subject_type           text NOT NULL DEFAULT 'user',
  subject_id             text,
  predicate              text NOT NULL,
  value                  jsonb,
  value_text             text,
  source                 text NOT NULL CHECK (source IN ('user_statement','tool_result','onboarding','inference','import')),
  source_event_id        uuid REFERENCES memory_events(id) ON DELETE SET NULL,
  confidence             numeric(3,2) NOT NULL CHECK (confidence BETWEEN 0 AND 1),
  confirmation           text NOT NULL DEFAULT 'unconfirmed' CHECK (confirmation IN ('confirmed','unconfirmed','rejected')),
  is_inferred            boolean NOT NULL DEFAULT false,
  sensitivity            text NOT NULL DEFAULT 'normal' CHECK (sensitivity IN ('normal','health','sensitive')),
  consent_scope          text NOT NULL DEFAULT 'memory',
  valid_from             timestamptz NOT NULL DEFAULT now(),
  valid_until            timestamptz,
  status                 text NOT NULL DEFAULT 'active' CHECK (status IN ('active','expired','superseded','disputed','deleted')),
  superseded_by          uuid REFERENCES memory_facts(id) ON DELETE SET NULL,
  evidence_event_ids     uuid[] NOT NULL DEFAULT '{}',
  derived_from_fact_ids  uuid[] NOT NULL DEFAULT '{}',
  retrieval_eligible     boolean NOT NULL DEFAULT true,
  retention_policy       text NOT NULL DEFAULT 'until_deleted',
  version                integer NOT NULL DEFAULT 1,
  created_at             timestamptz NOT NULL DEFAULT now(),
  updated_at             timestamptz NOT NULL DEFAULT now(),
  CHECK (valid_until IS NULL OR valid_until > valid_from),
  CHECK (memory_type <> 'temporal' OR valid_until IS NOT NULL),
  CHECK (NOT is_inferred OR source = 'inference'),
  CHECK (status <> 'deleted' OR (value IS NULL AND value_text IS NULL))
);
CREATE INDEX memory_facts_active ON memory_facts (user_id, predicate) WHERE status = 'active';
CREATE INDEX memory_facts_validity ON memory_facts (user_id, valid_until) WHERE status = 'active' AND valid_until IS NOT NULL;

CREATE TABLE memory_revisions (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  fact_id      uuid NOT NULL REFERENCES memory_facts(id) ON DELETE CASCADE,
  user_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  revision_no  integer NOT NULL,
  change_type  text NOT NULL CHECK (change_type IN ('create','update','supersede','expire','confirm','reject','dispute','delete')),
  old_value    jsonb,
  new_value    jsonb,
  changed_by   text NOT NULL CHECK (changed_by IN ('user','agent','system')),
  reason       text,
  created_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (fact_id, revision_no)
);

CREATE TABLE safety_constraints (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id          uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  constraint_type  text NOT NULL CHECK (constraint_type IN ('food_allergy','food_intolerance','diet_exclusion','diet_pattern',
                     'movement_restriction','movement_caution')),
  code             text NOT NULL,           -- e.g. 'allergen:peanut', 'exclude:onion_garlic', 'pattern:vertical_press'
  severity         text NOT NULL CHECK (severity IN ('avoid_strict','avoid','caution')),
  confirmed        boolean NOT NULL DEFAULT false,
  confirmed_at     timestamptz,
  source_fact_id   uuid REFERENCES memory_facts(id) ON DELETE SET NULL,
  note             text,
  valid_from       timestamptz NOT NULL DEFAULT now(),
  valid_until      timestamptz,
  status           text NOT NULL DEFAULT 'active' CHECK (status IN ('active','expired','removed')),
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now(),
  -- Only temporary movement cautions may be active without explicit confirmation
  CHECK (status <> 'active' OR confirmed OR constraint_type = 'movement_caution'),
  CHECK (NOT confirmed OR confirmed_at IS NOT NULL),
  CHECK (constraint_type <> 'movement_caution' OR valid_until IS NOT NULL)
);
CREATE UNIQUE INDEX safety_one_active ON safety_constraints (user_id, constraint_type, code) WHERE status = 'active';

CREATE TABLE memory_embeddings (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  fact_id     uuid NOT NULL REFERENCES memory_facts(id) ON DELETE CASCADE,
  model       text NOT NULL,
  embedding   vector(1536) NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (fact_id, model)
);
CREATE INDEX memory_embeddings_hnsw ON memory_embeddings USING hnsw (embedding vector_cosine_ops);
CREATE INDEX memory_embeddings_user ON memory_embeddings (user_id);
```

## 4. Training

```sql
CREATE TABLE asset_licenses (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  licence_code      text NOT NULL,          -- e.g. 'CC-BY-SA-4.0', 'PROPRIETARY', 'CC0-1.0'
  source_name       text NOT NULL,          -- e.g. 'Workout Guide (Bryl Lim) / Everkinetic'
  source_url        text,
  creator           text,
  attribution_text  text NOT NULL,
  modified          boolean NOT NULL DEFAULT false,
  share_alike       boolean NOT NULL DEFAULT false,
  notes             text,
  verified_by       text,
  verified_at       timestamptz
);

CREATE TABLE exercises (
  id                     text PRIMARY KEY,  -- canonical slug, e.g. 'db_bench_press_flat'
  name                   text NOT NULL,
  movement_pattern       text NOT NULL,
  primary_muscles        text[] NOT NULL,
  secondary_muscles      text[] NOT NULL DEFAULT '{}',
  equipment_types        text[] NOT NULL,
  load_mode              text NOT NULL CHECK (load_mode IN ('per_side','total','stack','bodyweight','band')),
  difficulty             smallint NOT NULL CHECK (difficulty BETWEEN 1 AND 5),
  setup_cues             text[] NOT NULL DEFAULT '{}',
  execution_cues         text[] NOT NULL DEFAULT '{}',
  common_mistakes        text[] NOT NULL DEFAULT '{}',
  contraindication_tags  text[] NOT NULL DEFAULT '{}',
  default_rep_min        smallint NOT NULL CHECK (default_rep_min BETWEEN 1 AND 50),
  default_rep_max        smallint NOT NULL CHECK (default_rep_max BETWEEN 1 AND 60),
  seconds_per_rep        numeric(3,1) NOT NULL DEFAULT 3.0,
  reviewed_by            text,
  reviewed_at            timestamptz,
  is_active              boolean NOT NULL DEFAULT true,
  version                integer NOT NULL DEFAULT 1,
  CHECK (default_rep_max >= default_rep_min)
);

CREATE TABLE exercise_aliases (
  exercise_id  text NOT NULL REFERENCES exercises(id) ON DELETE CASCADE,
  alias        text NOT NULL,
  language     text NOT NULL DEFAULT 'en' CHECK (language IN ('en','hi','hinglish')),
  PRIMARY KEY (exercise_id, alias)
);

CREATE TABLE exercise_substitutes (
  exercise_id    text NOT NULL REFERENCES exercises(id) ON DELETE CASCADE,
  substitute_id  text NOT NULL REFERENCES exercises(id) ON DELETE CASCADE,
  rank           smallint NOT NULL CHECK (rank >= 1),
  reason         text,
  PRIMARY KEY (exercise_id, substitute_id),
  CHECK (exercise_id <> substitute_id)
);

CREATE TABLE exercise_assets (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  exercise_id       text NOT NULL REFERENCES exercises(id) ON DELETE CASCADE,
  asset_type        text NOT NULL CHECK (asset_type IN ('2d_svg','image','video')),   -- 3D DEFERRED
  storage_key       text NOT NULL,
  asset_license_id  uuid NOT NULL REFERENCES asset_licenses(id),
  version           integer NOT NULL DEFAULT 1
);

CREATE TABLE equipment_profiles (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id        uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name           text NOT NULL,
  location_type  text NOT NULL CHECK (location_type IN ('commercial_gym','office_gym','apartment_gym','home','travel','other')),
  is_active      boolean NOT NULL DEFAULT false,
  created_at     timestamptz NOT NULL DEFAULT now(),
  updated_at     timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX one_active_equipment_profile ON equipment_profiles (user_id) WHERE is_active;

CREATE TABLE equipment_items (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  profile_id      uuid NOT NULL REFERENCES equipment_profiles(id) ON DELETE CASCADE,
  user_id         uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  equipment_type  text NOT NULL,
  nickname        text,
  load_mode       text NOT NULL CHECK (load_mode IN ('per_side','total','stack','bodyweight','band')),
  increments_kg   numeric(5,2)[] NOT NULL DEFAULT '{}',
  bar_weight_kg   numeric(5,2),
  min_load_kg     numeric(6,2),
  max_load_kg     numeric(6,2),
  confirmed       boolean NOT NULL DEFAULT true,
  CHECK (max_load_kg IS NULL OR min_load_kg IS NULL OR max_load_kg >= min_load_kg)
);

CREATE TABLE training_programs (
  id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id              uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name                 text NOT NULL,
  goal                 text NOT NULL,
  split_type           text NOT NULL CHECK (split_type IN ('full_body','upper_lower','ppl','ppl_upper_lower','custom')),
  days_per_week        smallint NOT NULL CHECK (days_per_week BETWEEN 1 AND 7),
  status               text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','active','completed','archived')),
  ruleset_version_id   uuid NOT NULL REFERENCES ruleset_versions(id),
  decision_id          uuid,
  started_on           date,
  created_at           timestamptz NOT NULL DEFAULT now(),
  updated_at           timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX one_active_program ON training_programs (user_id) WHERE status = 'active';

CREATE TABLE training_blocks (
  id                      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  program_id              uuid NOT NULL REFERENCES training_programs(id) ON DELETE CASCADE,
  user_id                 uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  block_index             smallint NOT NULL CHECK (block_index >= 1),
  phase                   text NOT NULL CHECK (phase IN ('baseline','progression','reassess','deload','maintenance')),
  start_date              date NOT NULL,
  end_date                date NOT NULL,
  weekly_volume_targets   jsonb NOT NULL DEFAULT '{}',   -- {muscle: hard_sets}
  CHECK (end_date >= start_date),
  UNIQUE (program_id, block_index)
);

CREATE TABLE planned_sessions (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  block_id           uuid NOT NULL REFERENCES training_blocks(id) ON DELETE CASCADE,
  user_id            uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  scheduled_date     date NOT NULL,
  scheduled_time     time,
  title              text NOT NULL,
  focus              text,
  estimated_minutes  smallint CHECK (estimated_minutes BETWEEN 5 AND 240),
  status             text NOT NULL DEFAULT 'planned' CHECK (status IN ('planned','completed','missed','rescheduled','skipped')),
  rescheduled_from   uuid REFERENCES planned_sessions(id) ON DELETE SET NULL,
  updated_at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX planned_sessions_user_date ON planned_sessions (user_id, scheduled_date);

CREATE TABLE planned_exercises (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  planned_session_id  uuid NOT NULL REFERENCES planned_sessions(id) ON DELETE CASCADE,
  user_id             uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  exercise_id         text NOT NULL REFERENCES exercises(id),
  equipment_item_id   uuid REFERENCES equipment_items(id) ON DELETE SET NULL,
  order_index         smallint NOT NULL,
  sets                smallint NOT NULL CHECK (sets BETWEEN 1 AND 10),
  rep_min             smallint NOT NULL CHECK (rep_min BETWEEN 1 AND 50),
  rep_max             smallint NOT NULL CHECK (rep_max BETWEEN 1 AND 60),
  target_rir          numeric(3,1) CHECK (target_rir BETWEEN 0 AND 5),
  tempo               text CHECK (tempo ~ '^[0-9X]-[0-9X]-[0-9X]-[0-9X]$'),
  rest_seconds        smallint CHECK (rest_seconds BETWEEN 0 AND 600),
  suggested_load      numeric(6,2) CHECK (suggested_load >= 0),
  load_unit           text NOT NULL DEFAULT 'kg' CHECK (load_unit IN ('kg','lb')),
  load_mode           text NOT NULL CHECK (load_mode IN ('per_side','total','stack','bodyweight','band')),
  rationale           text,
  progression_rule    text NOT NULL DEFAULT 'double_progression',
  CHECK (rep_max >= rep_min),
  UNIQUE (planned_session_id, order_index)
);

CREATE TABLE workout_sessions (
  id                    uuid PRIMARY KEY,               -- client-generated UUIDv7 (offline)
  user_id               uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  planned_session_id    uuid REFERENCES planned_sessions(id) ON DELETE SET NULL,
  equipment_profile_id  uuid REFERENCES equipment_profiles(id) ON DELETE SET NULL,
  started_at            timestamptz NOT NULL,
  ended_at              timestamptz,
  status                text NOT NULL DEFAULT 'in_progress' CHECK (status IN ('in_progress','completed','abandoned')),
  notes                 text,
  CHECK (ended_at IS NULL OR ended_at >= started_at)
);

CREATE TABLE set_logs (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id             uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  workout_session_id  uuid NOT NULL REFERENCES workout_sessions(id) ON DELETE CASCADE,
  exercise_id         text NOT NULL REFERENCES exercises(id),
  equipment_item_id   uuid REFERENCES equipment_items(id) ON DELETE SET NULL,
  set_index           smallint NOT NULL CHECK (set_index BETWEEN 1 AND 20),
  set_type            text NOT NULL DEFAULT 'working' CHECK (set_type IN ('warmup','working','backoff')),
  load_value          numeric(6,2) CHECK (load_value BETWEEN 0 AND 500),
  load_unit           text NOT NULL DEFAULT 'kg' CHECK (load_unit IN ('kg','lb')),
  load_mode           text NOT NULL CHECK (load_mode IN ('per_side','total','stack','bodyweight','band')),
  reps                smallint NOT NULL CHECK (reps BETWEEN 0 AND 100),
  rir                 numeric(3,1) CHECK (rir BETWEEN 0 AND 10),
  rpe                 numeric(3,1) CHECK (rpe BETWEEN 1 AND 10),
  discomfort          text NOT NULL DEFAULT 'none' CHECK (discomfort IN ('none','mild','pain')),
  source              text NOT NULL CHECK (source IN ('tap','voice','chat','import','watch')),
  client_mutation_id  uuid NOT NULL,
  logged_at           timestamptz NOT NULL DEFAULT now(),
  UNIQUE (user_id, client_mutation_id)
);
CREATE INDEX set_logs_history ON set_logs (user_id, exercise_id, equipment_item_id, logged_at DESC);

CREATE TABLE exercise_feedback (
  id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id              uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  exercise_id          text NOT NULL REFERENCES exercises(id),
  workout_session_id   uuid REFERENCES workout_sessions(id) ON DELETE SET NULL,
  enjoyment            smallint CHECK (enjoyment BETWEEN 1 AND 5),
  target_feel          smallint CHECK (target_feel BETWEEN 0 AND 3),
  soreness             smallint CHECK (soreness BETWEEN 0 AND 3),
  discomfort_level     text NOT NULL DEFAULT 'none' CHECK (discomfort_level IN ('none','mild','pain')),
  discomfort_location  text,
  note                 text,
  created_at           timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE exercise_response_profiles (
  user_id               uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  exercise_id           text NOT NULL REFERENCES exercises(id),
  exposures             integer NOT NULL DEFAULT 0,
  adherence_rate        numeric(4,3) CHECK (adherence_rate BETWEEN 0 AND 1),
  enjoyment_ewma        numeric(3,2),
  discomfort_events     integer NOT NULL DEFAULT 0,
  substitutions         integer NOT NULL DEFAULT 0,
  technique_confidence  numeric(3,2),
  e1rm_trend_slope      numeric(8,4),
  updated_at            timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, exercise_id)
);
```

## 5. Nutrition & food

```sql
CREATE TABLE food_sources (
  id                 text PRIMARY KEY,   -- 'usda_fdc','ifct_2017','indb','open_food_facts','forma_measured','user_entry'
  name               text NOT NULL,
  licence_code       text NOT NULL,
  licence_url        text,
  attribution_text   text,
  permission_status  text NOT NULL CHECK (permission_status IN ('open','granted','pending','denied','not_required')),
  permission_ref     text,
  isolated_store     boolean NOT NULL DEFAULT false,   -- true for ODbL data kept separate (FOOD_INTELLIGENCE §1)
  notes              text
);

CREATE TABLE food_items (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  source_id         text NOT NULL REFERENCES food_sources(id),
  source_record_id  text NOT NULL,
  name              text NOT NULL,
  local_names       text[] NOT NULL DEFAULT '{}',
  food_kind         text NOT NULL CHECK (food_kind IN ('raw','cooked','dish','packaged')),
  barcode           text,
  energy_kcal       numeric(7,2) NOT NULL CHECK (energy_kcal >= 0),   -- per 100 g
  protein_g         numeric(6,2) NOT NULL CHECK (protein_g >= 0),
  carb_g            numeric(6,2) NOT NULL CHECK (carb_g >= 0),
  fat_g             numeric(6,2) NOT NULL CHECK (fat_g >= 0),
  fibre_g           numeric(6,2) CHECK (fibre_g >= 0),
  sugar_g           numeric(6,2) CHECK (sugar_g >= 0),
  sodium_mg         numeric(8,2) CHECK (sodium_mg >= 0),
  micronutrients    jsonb NOT NULL DEFAULT '{}',
  diet_tags         text[] NOT NULL DEFAULT '{}',
  allergen_tags     text[] NOT NULL DEFAULT '{}',
  region            text,
  verified_by       text,
  retrieved_at      timestamptz NOT NULL DEFAULT now(),
  is_active         boolean NOT NULL DEFAULT true,
  UNIQUE (source_id, source_record_id),
  CHECK (protein_g + carb_g + fat_g <= 100.5)
);
CREATE INDEX food_items_barcode ON food_items (barcode) WHERE barcode IS NOT NULL;
CREATE INDEX food_items_allergens ON food_items USING gin (allergen_tags);

CREATE TABLE household_measures (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  food_item_id   uuid NOT NULL REFERENCES food_items(id) ON DELETE CASCADE,
  unit           text NOT NULL,      -- katori, glass, cup, tsp, tbsp, ladle, piece, roti, slice, idli, dosa ...
  size_label     text NOT NULL DEFAULT 'medium',
  grams_p50      numeric(7,2) NOT NULL CHECK (grams_p50 > 0),
  grams_p10      numeric(7,2),
  grams_p90      numeric(7,2),
  source         text NOT NULL CHECK (source IN ('measured','dietitian','literature','label')),
  method_note    text,
  UNIQUE (food_item_id, unit, size_label),
  CHECK (grams_p10 IS NULL OR grams_p10 <= grams_p50),
  CHECK (grams_p90 IS NULL OR grams_p90 >= grams_p50)
);

CREATE TABLE recipes (
  id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name                 text NOT NULL,
  variant              text NOT NULL DEFAULT 'homemade' CHECK (variant IN ('homemade','restaurant','pg_hostel','low_oil','high_protein','jain','regional')),
  region               text,
  total_cooked_yield_g numeric(8,2) CHECK (total_cooked_yield_g > 0),
  oil_g                numeric(7,2) CHECK (oil_g >= 0),
  method               text,
  source_id            text NOT NULL REFERENCES food_sources(id),
  dish_food_item_id    uuid REFERENCES food_items(id) ON DELETE SET NULL,
  reviewed_by          text,
  version              integer NOT NULL DEFAULT 1
);

CREATE TABLE recipe_ingredients (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  recipe_id      uuid NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
  food_item_id   uuid NOT NULL REFERENCES food_items(id),
  grams          numeric(8,2) NOT NULL CHECK (grams > 0),
  state          text NOT NULL DEFAULT 'raw' CHECK (state IN ('raw','cooked'))
);

CREATE TABLE food_prices (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  city          text NOT NULL,
  food_item_id  uuid NOT NULL REFERENCES food_items(id) ON DELETE CASCADE,
  unit          text NOT NULL,
  price         numeric(12,2) NOT NULL CHECK (price >= 0),
  currency      char(3) NOT NULL DEFAULT 'INR',
  as_of         date NOT NULL,
  source        text NOT NULL
);

CREATE TABLE personal_recipes (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name        text NOT NULL,
  status      text NOT NULL DEFAULT 'active' CHECK (status IN ('active','archived')),
  created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE personal_recipe_versions (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  personal_recipe_id  uuid NOT NULL REFERENCES personal_recipes(id) ON DELETE CASCADE,
  user_id             uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  version_no          integer NOT NULL CHECK (version_no >= 1),
  components          jsonb NOT NULL,      -- [{food_item_id, grams, brand?}]
  default_portion     jsonb NOT NULL DEFAULT '{}',
  cooking_method      text,
  nutrients_snapshot  jsonb NOT NULL,      -- computed totals at confirmation
  confirmed_at        timestamptz NOT NULL DEFAULT now(),
  UNIQUE (personal_recipe_id, version_no)
);

CREATE TABLE food_scans (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id           uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  mode              text NOT NULL CHECK (mode IN ('quick','precision','depth','barcode')),
  image_object_key  text,                      -- nulled when image deleted
  image_deleted_at  timestamptz,
  model_versions    jsonb NOT NULL DEFAULT '{}',
  components_raw    jsonb NOT NULL DEFAULT '[]',
  question_asked    text,
  user_corrections  jsonb NOT NULL DEFAULT '[]',
  processing_ms     integer CHECK (processing_ms >= 0),
  status            text NOT NULL DEFAULT 'processing' CHECK (status IN ('processing','ready','logged','discarded','failed')),
  created_at        timestamptz NOT NULL DEFAULT now(),
  CHECK (image_deleted_at IS NULL OR image_object_key IS NULL)
);

CREATE TABLE meal_logs (
  id                          uuid PRIMARY KEY,        -- client-generated (offline)
  user_id                     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  eaten_at                    timestamptz NOT NULL,
  meal_slot                   text NOT NULL CHECK (meal_slot IN ('breakfast','lunch','snack','pre_workout','post_workout','dinner','other')),
  source                      text NOT NULL CHECK (source IN ('photo','barcode','voice','text','search','personal_recipe','repeat')),
  personal_recipe_version_id  uuid REFERENCES personal_recipe_versions(id) ON DELETE SET NULL,
  food_scan_id                uuid REFERENCES food_scans(id) ON DELETE SET NULL,
  energy_kcal                 numeric(7,1) NOT NULL CHECK (energy_kcal >= 0),
  energy_kcal_p10             numeric(7,1),
  energy_kcal_p90             numeric(7,1),
  protein_g                   numeric(6,1) NOT NULL CHECK (protein_g >= 0),
  carb_g                      numeric(6,1) NOT NULL CHECK (carb_g >= 0),
  fat_g                       numeric(6,1) NOT NULL CHECK (fat_g >= 0),
  fibre_g                     numeric(6,1),
  calc_version                text NOT NULL,
  created_at                  timestamptz NOT NULL DEFAULT now(),
  updated_at                  timestamptz NOT NULL DEFAULT now(),
  CHECK (energy_kcal_p10 IS NULL OR energy_kcal_p10 <= energy_kcal),
  CHECK (energy_kcal_p90 IS NULL OR energy_kcal_p90 >= energy_kcal)
);
CREATE INDEX meal_logs_user_time ON meal_logs (user_id, eaten_at DESC);

CREATE TABLE meal_components (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  meal_log_id         uuid NOT NULL REFERENCES meal_logs(id) ON DELETE CASCADE,
  user_id             uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  food_item_id        uuid NOT NULL REFERENCES food_items(id),
  nutrient_source_id  text NOT NULL REFERENCES food_sources(id),
  grams               numeric(8,2) NOT NULL CHECK (grams > 0),
  grams_p10           numeric(8,2),
  grams_p90           numeric(8,2),
  household_quantity  numeric(6,2),
  household_unit      text,
  confidence          numeric(3,2) CHECK (confidence BETWEEN 0 AND 1),
  energy_kcal         numeric(7,1) NOT NULL,
  protein_g           numeric(6,1) NOT NULL,
  carb_g              numeric(6,1) NOT NULL,
  fat_g               numeric(6,1) NOT NULL
);

CREATE TABLE daily_log_status (
  user_id             uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  day                 date NOT NULL,
  nutrition_complete  boolean NOT NULL DEFAULT false,
  PRIMARY KEY (user_id, day)
);

CREATE TABLE nutrition_targets (
  id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id              uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  effective_from       date NOT NULL,
  energy_kcal          integer NOT NULL CHECK (energy_kcal BETWEEN 1200 AND 6000),   -- defence-in-depth for FOOD_INTELLIGENCE §6.2 floor
  energy_range_low     integer NOT NULL,
  energy_range_high    integer NOT NULL,
  protein_g            integer NOT NULL CHECK (protein_g BETWEEN 20 AND 400),
  carb_g               integer NOT NULL CHECK (carb_g >= 0),
  fat_g                integer NOT NULL CHECK (fat_g >= 0),
  fibre_g              integer,
  basis                text NOT NULL CHECK (basis IN ('initial_equation','adaptive','manual_override')),
  tdee_estimate_kcal   integer,
  ruleset_version_id   uuid NOT NULL REFERENCES ruleset_versions(id),
  decision_id          uuid,
  status               text NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed','active','superseded','rejected')),
  created_at           timestamptz NOT NULL DEFAULT now(),
  CHECK (energy_range_low <= energy_kcal AND energy_kcal <= energy_range_high)
);
CREATE UNIQUE INDEX one_active_nutrition_target ON nutrition_targets (user_id) WHERE status = 'active';

CREATE TABLE body_weight_logs (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  measured_at  timestamptz NOT NULL,
  weight_kg    numeric(5,2) NOT NULL CHECK (weight_kg BETWEEN 25 AND 400),
  trend_kg     numeric(5,2),
  source       text NOT NULL CHECK (source IN ('manual','healthkit','smart_scale','voice'))
);
CREATE INDEX body_weight_user_time ON body_weight_logs (user_id, measured_at DESC);

CREATE TABLE energy_expenditure_estimates (
  id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id              uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  week_start           date NOT NULL,
  tdee_kcal            integer NOT NULL,
  tdee_observed_kcal   integer,
  eligible             boolean NOT NULL,
  weigh_in_count       smallint NOT NULL,
  complete_day_ratio   numeric(4,3) NOT NULL,
  slope_kg_per_day     numeric(8,5),
  method_version       text NOT NULL,
  created_at           timestamptz NOT NULL DEFAULT now(),
  UNIQUE (user_id, week_start)
);
```

## 6. Physique, recovery, schedule

```sql
CREATE TABLE physique_checkins (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id            uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  taken_at           timestamptz NOT NULL DEFAULT now(),
  weight_kg          numeric(5,2) CHECK (weight_kg BETWEEN 25 AND 400),
  photo_object_keys  text[] NOT NULL DEFAULT '{}',
  photos_retained    boolean NOT NULL DEFAULT false,
  face_blurred       boolean NOT NULL DEFAULT true,
  notes              text
);

CREATE TABLE body_scans (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id            uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  checkin_id         uuid NOT NULL REFERENCES physique_checkins(id) ON DELETE CASCADE,
  method             text NOT NULL CHECK (method IN ('sam3d_mhr','prism_sdk','manual_parametric')),
  status             text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','processing','succeeded','failed')),
  mesh_object_key    text,
  model_versions     jsonb NOT NULL DEFAULT '{}',
  quality_score      numeric(4,3) CHECK (quality_score BETWEEN 0 AND 1),
  inputs_deleted_at  timestamptz,
  created_at         timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE body_measurements (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  checkin_id  uuid REFERENCES physique_checkins(id) ON DELETE CASCADE,
  scan_id     uuid REFERENCES body_scans(id) ON DELETE CASCADE,
  site        text NOT NULL CHECK (site IN ('waist','hip','chest','shoulders','neck','upper_arm_l','upper_arm_r',
                'thigh_l','thigh_r','calf_l','calf_r')),
  value_cm    numeric(5,1) NOT NULL CHECK (value_cm BETWEEN 10 AND 250),
  ci_low_cm   numeric(5,1),
  ci_high_cm  numeric(5,1),
  method      text NOT NULL CHECK (method IN ('tape','scan_estimate')),
  validated   boolean NOT NULL DEFAULT false,
  created_at  timestamptz NOT NULL DEFAULT now(),
  CHECK (method <> 'scan_estimate' OR (ci_low_cm IS NOT NULL AND ci_high_cm IS NOT NULL)),
  CHECK (ci_low_cm IS NULL OR ci_low_cm <= value_cm),
  CHECK (ci_high_cm IS NULL OR ci_high_cm >= value_cm)
);

CREATE TABLE recovery_observations (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id       uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  observed_on   date NOT NULL,
  kind          text NOT NULL CHECK (kind IN ('sleep_hours','sleep_quality','soreness','energy','stress','resting_hr','hrv_sdnn','steps')),
  value         numeric(8,2) NOT NULL,
  scale         text,
  muscle_group  text,
  source        text NOT NULL CHECK (source IN ('self_report','healthkit')),
  created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE schedule_preferences (
  user_id                    uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  timezone                   text NOT NULL,
  preferred_training_days    smallint[] NOT NULL DEFAULT '{}',     -- ISO weekday 1..7
  preferred_time             time,
  reminder_lead_minutes      smallint NOT NULL DEFAULT 20 CHECK (reminder_lead_minutes BETWEEN 0 AND 180),
  reminder_channel           text NOT NULL DEFAULT 'push' CHECK (reminder_channel IN ('push','alarm','voip_call')),
  followup_enabled           boolean NOT NULL DEFAULT false,
  quiet_start                time NOT NULL DEFAULT '22:00',
  quiet_end                  time NOT NULL DEFAULT '07:00',
  max_notifications_per_day  smallint NOT NULL DEFAULT 3 CHECK (max_notifications_per_day BETWEEN 0 AND 10),
  max_calls_per_day          smallint NOT NULL DEFAULT 1 CHECK (max_calls_per_day BETWEEN 0 AND 3),
  max_calls_per_week         smallint NOT NULL DEFAULT 4 CHECK (max_calls_per_week BETWEEN 0 AND 14),
  work_schedule              jsonb NOT NULL DEFAULT '{}',
  updated_at                 timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE temporary_modes (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  mode         text NOT NULL CHECK (mode IN ('busy_workweek','exam','vacation','travel','hotel_gym','home_workout',
                 'limited_equipment','short_session','maintenance','recovery','shift_change')),
  params       jsonb NOT NULL DEFAULT '{}',
  starts_at    timestamptz NOT NULL,
  ends_at      timestamptz NOT NULL,
  status       text NOT NULL DEFAULT 'active' CHECK (status IN ('scheduled','active','expired','cancelled')),
  decision_id  uuid,
  CHECK (ends_at > starts_at)
);
```

## 7. Agent, conversations, accountability, decisions

```sql
CREATE TABLE action_approvals (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id         uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  tool_name       text NOT NULL,
  payload         jsonb NOT NULL,
  payload_sha256  text NOT NULL CHECK (length(payload_sha256) = 64),
  summary         text NOT NULL,
  status          text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected','expired','superseded')),
  requested_via   text NOT NULL CHECK (requested_via IN ('chat','coach_call','gym_mode','incoming_call','background','app')),
  decided_via     text CHECK (decided_via IN ('voice','tap')),
  expires_at      timestamptz NOT NULL,
  decided_at      timestamptz,
  created_at      timestamptz NOT NULL DEFAULT now(),
  CHECK ((status IN ('approved','rejected')) = (decided_at IS NOT NULL))
);
CREATE INDEX approvals_pending ON action_approvals (user_id, expires_at) WHERE status = 'pending';

CREATE TABLE responsibilities (
  id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id                uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  objective_text         text NOT NULL,
  action_type            text NOT NULL CHECK (action_type IN ('pre_workout_reminder','missed_workout_followup','morning_briefing',
                           'weekly_review','block_reassessment','meal_log_nudge','physique_checkin_reminder',
                           'temporary_mode_expiry','grocery_list','recovery_checkin')),
  trigger_type           text NOT NULL CHECK (trigger_type IN ('schedule','event')),
  rrule                  text,
  event_type             text,
  timezone               text NOT NULL,
  conditions             jsonb NOT NULL DEFAULT '{}',
  allowed_tools          text[] NOT NULL,
  required_permissions   text[] NOT NULL DEFAULT '{}',
  max_contacts_per_day   smallint NOT NULL DEFAULT 1,
  max_contacts_per_week  smallint NOT NULL DEFAULT 7,
  next_run_at            timestamptz,
  last_run_status        text,
  expires_at             timestamptz,
  review_at              timestamptz,
  paused                 boolean NOT NULL DEFAULT false,
  created_by             text NOT NULL CHECK (created_by IN ('user','agent','onboarding')),
  approval_id            uuid REFERENCES action_approvals(id) ON DELETE SET NULL,
  created_at             timestamptz NOT NULL DEFAULT now(),
  updated_at             timestamptz NOT NULL DEFAULT now(),
  CHECK ((trigger_type = 'schedule' AND rrule IS NOT NULL) OR (trigger_type = 'event' AND event_type IS NOT NULL))
);
CREATE INDEX responsibilities_due ON responsibilities (next_run_at) WHERE NOT paused;

CREATE TABLE responsibility_runs (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  responsibility_id  uuid NOT NULL REFERENCES responsibilities(id) ON DELETE CASCADE,
  user_id            uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  scheduled_for      timestamptz NOT NULL,
  dedupe_key         text NOT NULL UNIQUE,      -- '{responsibility_id}:{occurrence_utc}'
  status             text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','succeeded','skipped','failed')),
  skip_reason        text,
  outputs            jsonb NOT NULL DEFAULT '{}',
  attempts           smallint NOT NULL DEFAULT 0,
  started_at         timestamptz,
  finished_at        timestamptz
);

CREATE TABLE scheduled_contacts (
  id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id               uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  responsibility_id     uuid REFERENCES responsibilities(id) ON DELETE SET NULL,
  planned_session_id    uuid REFERENCES planned_sessions(id) ON DELETE SET NULL,
  kind                  text NOT NULL CHECK (kind IN ('push','local_notification','alarm','voip_call')),  -- PSTN DEFERRED (CH-04)
  scheduled_for         timestamptz NOT NULL,
  timezone              text NOT NULL,
  status                text NOT NULL DEFAULT 'scheduled' CHECK (status IN ('scheduled','delivered','acknowledged','declined',
                          'missed','cancelled','failed')),
  dedupe_key            text NOT NULL UNIQUE,
  payload               jsonb NOT NULL DEFAULT '{}',
  client_ack_id         text,              -- AlarmKit alarm id / CallKit UUID reported by the device
  delivered_at          timestamptz,
  outcome_at            timestamptz,
  created_at            timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX scheduled_contacts_due ON scheduled_contacts (scheduled_for) WHERE status = 'scheduled';

CREATE TABLE conversations (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  channel      text NOT NULL CHECK (channel IN ('chat','coach_call','gym_mode','incoming_call','onboarding','voice_note')),
  memory_mode  text NOT NULL DEFAULT 'normal' CHECK (memory_mode IN ('normal','temporary')),
  started_at   timestamptz NOT NULL DEFAULT now(),
  ended_at     timestamptz
);

CREATE TABLE conversation_messages (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  conversation_id  uuid NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  user_id          uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  role             text NOT NULL CHECK (role IN ('user','assistant','tool','system_event')),
  content_text     text,
  redacted         boolean NOT NULL DEFAULT false,
  created_at       timestamptz NOT NULL DEFAULT now(),
  expires_at       timestamptz                -- transcript retention (SECURITY §7)
);
CREATE INDEX messages_conv_time ON conversation_messages (conversation_id, created_at);
CREATE INDEX messages_expiry ON conversation_messages (expires_at) WHERE expires_at IS NOT NULL;

CREATE TABLE conversation_summaries (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  conversation_id  uuid NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  user_id          uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  summary_text     text NOT NULL,
  quoted_fact_ids  uuid[] NOT NULL DEFAULT '{}',   -- regenerate if any is deleted
  created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE voice_sessions (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id            uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  conversation_id    uuid REFERENCES conversations(id) ON DELETE SET NULL,
  mode               text NOT NULL CHECK (mode IN ('coach_call','gym_mode','incoming_call','voice_note')),
  provider           text NOT NULL,
  model              text NOT NULL,
  room_name          text,
  started_at         timestamptz NOT NULL DEFAULT now(),
  ended_at           timestamptz,
  billable_seconds   integer NOT NULL DEFAULT 0 CHECK (billable_seconds >= 0),
  audio_in_tokens    integer NOT NULL DEFAULT 0,
  audio_out_tokens   integer NOT NULL DEFAULT 0,
  cached_tokens      integer NOT NULL DEFAULT 0,
  end_reason         text CHECK (end_reason IN ('user_ended','idle','cap_reached','network','error','declined','missed')),
  latency_metrics    jsonb NOT NULL DEFAULT '{}',    -- first_audio_ms p50/p95, interruption_stop_ms, underruns
  audio_retained     boolean NOT NULL DEFAULT false
);

CREATE TABLE tool_executions (
  id                      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id                 uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  conversation_id         uuid REFERENCES conversations(id) ON DELETE SET NULL,
  responsibility_run_id   uuid REFERENCES responsibility_runs(id) ON DELETE SET NULL,
  tool_name               text NOT NULL,
  tool_version            text NOT NULL,
  tier                    text NOT NULL CHECK (tier IN ('T0','T1','T2','T3')),
  idempotency_key         text NOT NULL,
  approval_id             uuid REFERENCES action_approvals(id) ON DELETE SET NULL,
  input                   jsonb NOT NULL,
  output                  jsonb,
  status                  text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','succeeded','failed','rejected','duplicate')),
  error_code              text,
  model_version           text,
  prompt_version          text,
  started_at              timestamptz NOT NULL DEFAULT now(),
  finished_at             timestamptz,
  UNIQUE (user_id, idempotency_key),
  CHECK (tier <> 'T2' OR status <> 'succeeded' OR approval_id IS NOT NULL),
  CHECK (tier <> 'T3' OR status IN ('rejected','failed'))
);

CREATE TABLE coach_decisions (
  id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id              uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  category             text NOT NULL CHECK (category IN ('training_plan','progression','deload','swap','reschedule',
                         'nutrition_target','meal_plan','temporary_mode','responsibility','memory','recovery')),
  proposed_action      jsonb NOT NULL,
  previous_state       jsonb,
  proposed_state       jsonb NOT NULL,
  inputs               jsonb NOT NULL DEFAULT '{}',     -- ids of set_logs, meal_logs, check-ins
  memory_fact_ids      uuid[] NOT NULL DEFAULT '{}',
  constraints_applied  text[] NOT NULL DEFAULT '{}',
  ruleset_version_id   uuid REFERENCES ruleset_versions(id),
  model_version        text,
  confidence           numeric(3,2) CHECK (confidence BETWEEN 0 AND 1),
  approval_required    boolean NOT NULL,
  approval_id          uuid REFERENCES action_approvals(id) ON DELETE SET NULL,
  execution_status     text NOT NULL DEFAULT 'proposed' CHECK (execution_status IN ('proposed','approved','executed','rejected',
                         'expired','undone','failed')),
  user_feedback        text,
  outcome_ref          jsonb,
  created_at           timestamptz NOT NULL DEFAULT now(),
  CHECK (NOT approval_required OR execution_status NOT IN ('executed') OR approval_id IS NOT NULL)
);
CREATE INDEX decisions_user_time ON coach_decisions (user_id, created_at DESC);
```

## 8. Governance, privacy, sync

```sql
CREATE TABLE audit_events (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  user_id      uuid,                       -- no FK: audit survives erasure (pseudonymous)
  actor_type   text NOT NULL CHECK (actor_type IN ('user','agent','system','admin')),
  actor_id     text,
  action       text NOT NULL,              -- e.g. 'memory.deleted', 'tool.executed', 'consent.withdrawn'
  entity_type  text,
  entity_id    text,
  metadata     jsonb NOT NULL DEFAULT '{}',   -- never raw content or PII
  occurred_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX audit_user_time ON audit_events (user_id, occurred_at DESC);

CREATE OR REPLACE FUNCTION forbid_mutation() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'audit_events is append-only'; END $$;
CREATE TRIGGER audit_events_append_only BEFORE UPDATE OR DELETE ON audit_events
  FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

CREATE TABLE deletion_requests (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id       uuid NOT NULL,              -- no FK: must outlive the user row
  scope         text NOT NULL CHECK (scope IN ('account','memory_category','memory_fact','transcripts','photos','voice_data')),
  scope_ref     text,
  status        text NOT NULL DEFAULT 'received' CHECK (status IN ('received','in_progress','completed','failed')),
  steps         jsonb NOT NULL DEFAULT '[]',     -- per-store completion evidence
  requested_at  timestamptz NOT NULL DEFAULT now(),
  completed_at  timestamptz
);

CREATE TABLE sync_mutations (
  id            uuid NOT NULL,              -- client UUIDv7
  user_id       uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  device_id     uuid REFERENCES devices(id) ON DELETE SET NULL,
  entity        text NOT NULL,
  op            text NOT NULL CHECK (op IN ('insert','update','delete')),
  payload_hash  text NOT NULL,
  base_version  integer,
  status        text NOT NULL CHECK (status IN ('applied','duplicate','conflict','rejected')),
  result        jsonb NOT NULL DEFAULT '{}',
  received_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, id)
);
```

## 9. Row-level security, roles, triggers

User-scoped work runs as `forma_app` (no `BYPASSRLS`) with `SET LOCAL app.user_id = '<uuid>'` at the start of every transaction. Since migration 0002 (§13), the API logs in as `forma_api` (NOINHERIT) and switches with `SET LOCAL ROLE` to `forma_app`, or to `forma_auth` for sign-in and refresh. Background workers do the same per job. `forma_admin` (break-glass, `BYPASSRLS`) is used only through an audited procedure.

```sql
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'forma_app') THEN
    CREATE ROLE forma_app NOLOGIN;
  END IF;
END $$;

GRANT USAGE ON SCHEMA public TO forma_app;

-- Catalogue tables: read-only for the app role
GRANT SELECT ON exercises, exercise_aliases, exercise_substitutes, exercise_assets, asset_licenses,
                food_sources, food_items, household_measures, recipes, recipe_ingredients, food_prices,
                ruleset_versions, knowledge_sources TO forma_app;

-- users: a user sees only their own row
ALTER TABLE users ENABLE ROW LEVEL SECURITY;
ALTER TABLE users FORCE ROW LEVEL SECURITY;
CREATE POLICY users_self ON users USING (id = app_current_user_id()) WITH CHECK (id = app_current_user_id());
GRANT SELECT, INSERT, UPDATE ON users TO forma_app;

-- Every table with a user_id column (except append-only/erasure tables) gets an owner-only policy
DO $$
DECLARE t text;
BEGIN
  FOR t IN
    SELECT c.table_name FROM information_schema.columns c
    JOIN information_schema.tables tb ON tb.table_name = c.table_name AND tb.table_schema = c.table_schema
    WHERE c.table_schema = 'public' AND c.column_name = 'user_id' AND tb.table_type = 'BASE TABLE'
      AND c.table_name NOT IN ('audit_events','deletion_requests')
  LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY %I ON %I USING (user_id = app_current_user_id()) WITH CHECK (user_id = app_current_user_id())',
                   t || '_owner', t);
    EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO forma_app', t);
  END LOOP;
END $$;

-- Audit: app may append, never read others' or modify
ALTER TABLE audit_events ENABLE ROW LEVEL SECURITY;
CREATE POLICY audit_insert_only ON audit_events FOR INSERT WITH CHECK (true);
GRANT INSERT ON audit_events TO forma_app;

-- Deletion requests: user can create/read their own
ALTER TABLE deletion_requests ENABLE ROW LEVEL SECURITY;
CREATE POLICY deletion_owner ON deletion_requests USING (user_id = app_current_user_id()) WITH CHECK (user_id = app_current_user_id());
GRANT SELECT, INSERT ON deletion_requests TO forma_app;

-- updated_at maintenance
DO $$
DECLARE t text;
BEGIN
  FOR t IN SELECT table_name FROM information_schema.columns
           WHERE table_schema = 'public' AND column_name = 'updated_at'
  LOOP
    EXECUTE format('CREATE TRIGGER %I BEFORE UPDATE ON %I FOR EACH ROW EXECUTE FUNCTION set_updated_at()',
                   t || '_set_updated_at', t);
  END LOOP;
END $$;
```

## 10. Relationship map (abridged)

```
users ─┬─ user_profiles, agent_profiles, schedule_preferences (1:1)
       ├─ devices, consent_records, subscriptions, usage_ledger
       ├─ memory_events ─< memory_facts ─< memory_revisions, memory_embeddings
       │                       └─< safety_constraints (source_fact_id)
       ├─ equipment_profiles ─< equipment_items
       ├─ training_programs ─< training_blocks ─< planned_sessions ─< planned_exercises
       ├─ workout_sessions ─< set_logs ; exercise_feedback ; exercise_response_profiles
       ├─ meal_logs ─< meal_components ; food_scans ; personal_recipes ─< personal_recipe_versions
       ├─ nutrition_targets ; body_weight_logs ; energy_expenditure_estimates ; daily_log_status
       ├─ physique_checkins ─< body_scans ─< body_measurements
       ├─ recovery_observations ; temporary_modes
       ├─ conversations ─< conversation_messages, conversation_summaries, voice_sessions
       ├─ responsibilities ─< responsibility_runs ; scheduled_contacts
       ├─ action_approvals ; tool_executions ; coach_decisions ; sync_mutations
       └─ auth_session_families ─< auth_refresh_tokens   (§13; plus auth_rate_limits, no user_id)
catalogue: exercises ─< exercise_aliases, exercise_substitutes, exercise_assets >─ asset_licenses
           food_sources ─< food_items ─< household_measures ; recipes ─< recipe_ingredients ; food_prices
governance: ruleset_versions, knowledge_sources, audit_events, deletion_requests
```

## 11. Mapping from the original entity list

Every entity in the original master context is covered or explicitly scheduled — none silently dropped.

| Original entity | Implemented as |
|---|---|
| user_preferences, user_goals | user_profiles, agent_profiles, schedule_preferences (+ goal history in memory_facts) |
| usage_records | usage_ledger |
| memory_relationships | memory_facts.evidence_event_ids / derived_from_fact_ids / superseded_by |
| personal_context_summaries, conversation_sessions | conversation_summaries, conversations |
| call_events, reminder_jobs, call_schedules, alarm preferences, call permissions | scheduled_contacts, voice_sessions, schedule_preferences, consent_records |
| exercise_catalog, exercise_asset_licenses | exercises, asset_licenses |
| gym_profiles, gym_equipment | equipment_profiles, equipment_items |
| workout_exercises, exercise_sets, training_schedule | planned_exercises, set_logs, planned_sessions |
| food_ingredients, food_products, nutrition_records, recipe_catalog | food_items (kind raw/cooked/dish/packaged, nutrients per 100 g), recipes |
| food_scan_results | food_scans |
| physique_measurements, measurement_estimates, body_scan_assets, scan_processing_jobs | body_measurements (method tape/scan_estimate), body_scans (status, mesh key) |
| recovery_signals | recovery_observations |
| agent_responsibilities, responsibility_executions | responsibilities, responsibility_runs |
| model_versions, safety_rules | version columns on executions/decisions; ruleset_versions (domain = safety) |
| sync_events | sync_mutations |
| progress_comparisons | computed on demand by compare_progress (no table) |
| grocery_plans | **R3 migration** (`grocery_plans`, `grocery_plan_items`) |
| HealthKit synchronization metadata | **R3 migration** (`healthkit_sync_state`: anchors per data type) |

## 12. Retention jobs (reference)

| Data | Default | Job |
|---|---|---|
| conversation_messages | 30 days (user may choose 0/30/365) | nightly delete where `expires_at < now()` |
| food_scans.image_object_key | delete after logging or 24 h | hourly |
| physique photos | kept only if `photos_retained`; else deleted after scan | hourly |
| body_scans inputs | deleted after processing | on completion |
| voice audio | never stored by default (`audio_retained = false`) | — |
| usage_ledger | 24 months | monthly |
| audit_events | 24 months, pseudonymous | monthly partition drop |
| idempotency_records | 30 days (replay window 48 h) | daily sweep (M6 scheduler) |
| auth_refresh_tokens | delete 7 days after `expires_at` | daily |
| auth_session_families | delete 90 days after `revoked_at` (tokens cascade) | daily |
| auth_rate_limits | delete windows older than the longest limit window | on write + hourly |

## 13. Migration 0002_auth — sessions, refresh tokens, auth rate limits

Implements TRD ADR-007 and SECURITY §3/§4 under decisions D-010 to D-012 (MASTER_CONTEXT §9).

- **Roles.** `forma_auth` (NOLOGIN) is the only role that can reach rows before a user is known:
  it looks up users by Apple `sub` and sessions by refresh-token hash. It can read just
  `users (id, apple_sub, status)` and has no grant on any health table. The API logs in as
  `forma_api` (LOGIN, NOINHERIT, no BYPASSRLS), a member of `forma_app` and `forma_auth` through
  grants made `WITH INHERIT FALSE` (PostgreSQL 16+ sets inheritance per membership);
  because it does not inherit, every transaction must `SET LOCAL ROLE` to one of them.
  Login roles, passwords and memberships are cluster-wide, so they are provisioned outside
  migrations (`scripts/sql/provision_roles.sql`) and never changed by a downgrade.
- **Sessions.** One `auth_session_families` row per device sign-in; one `auth_refresh_tokens` row
  per refresh generation. Only SHA-256 hashes of tokens and idempotency keys are stored. Every
  state change locks the family row (`SELECT … FOR UPDATE`) first, so rotation, reuse
  detection, logout and revoke-all are serialized per family; revoke-all locks a user's
  families in `id` order. Sign-in also takes a transaction-scoped advisory lock on
  (user, install), so concurrent retries with one Idempotency-Key create one family.
- **`forma_auth`** can change only `active` families (advance the generation, or revoke for
  `reuse_detected`) and can set a token's `rotated_at` once. It cannot reactivate a family,
  revoke for any other reason, or un-rotate a token.
- **`forma_app`** can list its own families (no token data) and only move them from `active`
  to `revoked` for `logout` / `revoke_all`. It cannot create sessions, read or change tokens,
  or reactivate a family.
- **Rate limits** are fixed-window counters shared by all API instances. Buckets are HMACs,
  never raw IP addresses or Apple `sub` values.

```sql
-- migration: 0002_auth
-- =========================================================
-- 0002_auth — forma_auth role, sessions, refresh tokens, rate limits
-- =========================================================
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'forma_auth') THEN
    CREATE ROLE forma_auth NOLOGIN;
  END IF;
END $$;

GRANT USAGE ON SCHEMA public TO forma_auth;

CREATE TABLE auth_session_families (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id             uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  install_id          uuid NOT NULL,                 -- device binding: refresh must present the same id
  status              text NOT NULL DEFAULT 'active' CHECK (status IN ('active','revoked')),
  current_generation  integer NOT NULL DEFAULT 0 CHECK (current_generation >= 0),
  created_at          timestamptz NOT NULL DEFAULT now(),
  revoked_at          timestamptz,
  revoked_reason      text CHECK (revoked_reason IN ('logout','reuse_detected','revoke_all','account_deleted')),
  UNIQUE (id, user_id),
  CHECK ((status = 'revoked') = (revoked_at IS NOT NULL)),
  CHECK ((status = 'revoked') = (revoked_reason IS NOT NULL))
);
CREATE INDEX auth_families_user ON auth_session_families (user_id);

CREATE TABLE auth_refresh_tokens (
  id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  family_id             uuid NOT NULL,
  user_id               uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  generation            integer NOT NULL CHECK (generation >= 0),
  token_hash            bytea NOT NULL UNIQUE CHECK (length(token_hash) = 32),
  idempotency_key_hash  bytea NOT NULL CHECK (length(idempotency_key_hash) = 32),
  issued_at             timestamptz NOT NULL DEFAULT now(),
  expires_at            timestamptz NOT NULL,
  rotated_at            timestamptz,
  FOREIGN KEY (family_id, user_id) REFERENCES auth_session_families (id, user_id) ON DELETE CASCADE,
  UNIQUE (family_id, generation),
  CHECK (expires_at > issued_at),
  CHECK (rotated_at IS NULL OR rotated_at >= issued_at)
);

CREATE TABLE auth_rate_limits (
  bucket        bytea NOT NULL CHECK (length(bucket) = 32),   -- HMAC of scope + key; never raw IP/sub
  window_start  timestamptz NOT NULL,
  hits          integer NOT NULL CHECK (hits >= 1),
  PRIMARY KEY (bucket, window_start)
);

ALTER TABLE auth_session_families ENABLE ROW LEVEL SECURITY;
ALTER TABLE auth_session_families FORCE ROW LEVEL SECURITY;
ALTER TABLE auth_refresh_tokens ENABLE ROW LEVEL SECURITY;
ALTER TABLE auth_refresh_tokens FORCE ROW LEVEL SECURITY;
ALTER TABLE auth_rate_limits ENABLE ROW LEVEL SECURITY;
ALTER TABLE auth_rate_limits FORCE ROW LEVEL SECURITY;

-- forma_auth: pre-auth lookups and token state (D-010)
CREATE POLICY auth_families_auth_select ON auth_session_families FOR SELECT TO forma_auth USING (true);
CREATE POLICY auth_families_auth_insert ON auth_session_families FOR INSERT TO forma_auth
  WITH CHECK (status = 'active' AND current_generation = 0);
-- Only active families can change (never reactivated); forma_auth revokes only for reuse.
CREATE POLICY auth_families_auth_update ON auth_session_families FOR UPDATE TO forma_auth
  USING (status = 'active')
  WITH CHECK (status = 'active' OR revoked_reason = 'reuse_detected');
GRANT SELECT, INSERT ON auth_session_families TO forma_auth;
GRANT UPDATE (status, current_generation, revoked_at, revoked_reason) ON auth_session_families TO forma_auth;

CREATE POLICY auth_tokens_auth_select ON auth_refresh_tokens FOR SELECT TO forma_auth USING (true);
CREATE POLICY auth_tokens_auth_insert ON auth_refresh_tokens FOR INSERT TO forma_auth
  WITH CHECK (rotated_at IS NULL);
-- rotated_at is set once and never cleared.
CREATE POLICY auth_tokens_auth_update ON auth_refresh_tokens FOR UPDATE TO forma_auth
  USING (rotated_at IS NULL) WITH CHECK (rotated_at IS NOT NULL);
GRANT SELECT, INSERT ON auth_refresh_tokens TO forma_auth;
GRANT UPDATE (rotated_at) ON auth_refresh_tokens TO forma_auth;

CREATE POLICY auth_rate_limits_auth ON auth_rate_limits TO forma_auth USING (true) WITH CHECK (true);
GRANT SELECT, INSERT, UPDATE, DELETE ON auth_rate_limits TO forma_auth;

CREATE POLICY users_auth_select ON users FOR SELECT TO forma_auth USING (true);
CREATE POLICY users_auth_insert ON users FOR INSERT TO forma_auth
  WITH CHECK (status = 'active' AND deleted_at IS NULL);
GRANT SELECT (id, apple_sub, status) ON users TO forma_auth;
GRANT INSERT (apple_sub, adult_declared_at, locale, timezone, country_code) ON users TO forma_auth;

GRANT INSERT ON audit_events TO forma_auth;

-- forma_app: list own sessions (no token data) and revoke them; nothing else (D-010)
CREATE POLICY auth_families_owner_select ON auth_session_families FOR SELECT TO forma_app
  USING (user_id = app_current_user_id());
CREATE POLICY auth_families_owner_revoke ON auth_session_families FOR UPDATE TO forma_app
  USING (user_id = app_current_user_id() AND status = 'active')
  WITH CHECK (user_id = app_current_user_id() AND status = 'revoked'
              AND revoked_reason IN ('logout','revoke_all'));
GRANT SELECT (id, install_id, status, created_at, revoked_at, revoked_reason) ON auth_session_families TO forma_app;
GRANT UPDATE (status, revoked_at, revoked_reason) ON auth_session_families TO forma_app;
```

## 14. Migration 0003_audit — role-scoped audit inserts

Implements D-014 (MASTER_CONTEXT §9). 0001's `audit_insert_only` policy allowed any role to
insert any audit row, so a user's transaction could write events naming another user.

- **`forma_app`** may insert only rows for the session's user (`user_id = app.user_id`), as
  `user`, `agent` or `system`. `admin` events come from the break-glass path, never the API.
- **`forma_auth`** works before a user is known, so `user_id` cannot come from the session;
  it may insert only `auth.*` actions, as `user` or `system`, for a named user.
- **Identifiers are not free text.** A `user` actor's `actor_id` must be the row's `user_id`;
  a system actor is a short lower-case name (e.g. `auth`); `entity_id` is a UUID.
- **Shape checks.** `action` is dotted lower-case (`domain.event`); `metadata` is a JSON object
  of at most 2 KiB. Metadata keys and types are fixed per action by the typed registry in
  `backend/app/audit/events.py`, which refuses free-text string fields: a string must match a
  reviewed format from `backend/app/audit/formats.py`, so raw content and PII have no field
  to land in.
- **Existing rows.** The CHECKs are added `NOT VALID`: they apply to every new row, while rows
  written before 0003 stay exactly as recorded (they are evidence and append-only). A
  populated-upgrade test covers this.
- **Retention** (24 months, §12) is enforced by the M6 scheduler job; the table is not
  partitioned yet (D-014).

```sql
-- migration: 0003_audit
-- =========================================================
-- 0003_audit — role-scoped audit inserts and shape checks
-- =========================================================
DROP POLICY audit_insert_only ON audit_events;
CREATE POLICY audit_app_insert ON audit_events FOR INSERT TO forma_app
  WITH CHECK (user_id = app_current_user_id() AND actor_type IN ('user','agent','system')
              AND (actor_type <> 'user' OR actor_id = user_id::text));
CREATE POLICY audit_auth_insert ON audit_events FOR INSERT TO forma_auth
  WITH CHECK (user_id IS NOT NULL AND action LIKE 'auth.%' AND actor_type IN ('user','system')
              AND (actor_type <> 'user' OR actor_id = user_id::text));

-- NOT VALID: enforced for every new row; rows written before 0003 are kept as they are
-- (audit evidence is append-only and is never rewritten to fit a newer rule).
ALTER TABLE audit_events
  ADD CONSTRAINT audit_events_action_format
    CHECK (action ~ '^[a-z_]+(\.[a-z_]+)+$') NOT VALID,
  ADD CONSTRAINT audit_events_metadata_object
    CHECK (jsonb_typeof(metadata) = 'object') NOT VALID,
  ADD CONSTRAINT audit_events_metadata_size
    CHECK (octet_length(metadata::text) <= 2048) NOT VALID,
  ADD CONSTRAINT audit_events_actor_id_format
    CHECK (actor_id IS NULL
           OR actor_id ~ '^([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[a-z_]{1,32})$') NOT VALID,
  ADD CONSTRAINT audit_events_entity_id_format
    CHECK (entity_id IS NULL
           OR entity_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$') NOT VALID;
```

## 15. Migration 0004_consent — consent history the app cannot rewrite

Implements D-013 (MASTER_CONTEXT §9) and FR-PRV-001/003. 0001's generic owner policy let
`forma_app` update and delete consent records, so consent history could be rewritten.

- **Supersede chain.** A purpose's current decision is its open row (`withdrawn_at IS NULL`,
  at most one per purpose by `consent_one_open_per_purpose`). `granted_at` is when that
  decision was made (yes or no) and `withdrawn_at` is when a later decision superseded it.
  No row means never asked, which counts as not granted; every purpose defaults to off.
  Both come from one database timestamp taken after the user's consent lock is held. If the
  database clock has stepped back behind the open row's decision, the change takes effect at
  that decision's time instead: the close never predates its row, and the replacement row's
  `granted_at` always equals the closed row's `withdrawn_at`, so each purpose's history stays
  one ordered chain. Each change's audit event (`consent.*`) is stamped with the same time
  (`occurred_at`), so the audit trail orders decisions the same way.
- **`forma_app`** may read its own rows, insert open rows for its own user, and close an open
  row by setting `withdrawn_at`, once. It cannot delete rows, change any other column, or
  reopen a closed row. Account deletion still removes rows through the `users` foreign key.
- **Published notices are the authority.** `consent_notice_versions` lists every notice
  version that is live, with its `material` flag and the SHA-256 of each locale's text. It
  is written only by the owner (`make db-notices`, a deploy step) and is immutable: a
  trigger refuses UPDATE and DELETE, so a published version's text can never change. Every
  API instance reads it in the consent transaction, so instances running different code
  agree on the current version and on who must consent again. `notice_version` on a consent
  record names a published version; grants must name the current one.
- **Idempotency.** `idempotency_records` stores, per user and `Idempotency-Key`, the request
  fingerprint and the response, written in the same transaction as the consent change. A
  retry within 48 h gets the stored response; the same key with a different body, or after
  48 h, is refused, so a delayed retry can never re-apply an old decision. Rows are kept
  30 days (M6 sweep, §12), deleted with the account, and not exported (a retry cache, not
  user content).
- **Locks.** A consent change takes the user's consent advisory lock exclusively; the
  feature check `require_consent` takes it shared and holds it to commit, so a withdrawal
  waits for protected writes in flight and later protected writes see the withdrawal.
  Changes also lock the user row and the calling session `FOR SHARE`, so suspension,
  logout or revocation either lands first (the change is refused) or waits for it.
- **Dependencies** (`transcript_retention → voice_processing`, `call_recording → voip_calls`,
  `physique_photos → cloud_image_processing`) are enforced in `app/consent`: a new grant
  needs its parent's *effective* consent, and withdrawing a parent withdraws its
  dependents in the same transaction.
- **Existing rows.** The new CHECKs are `NOT VALID` and the version format applies only to
  open rows, so consent evidence written before 0004 (e.g. a `v1` notice) is kept as it is
  and can still be closed. A grant on an unpublished version never counts as consent. A
  closed row with no open successor is a withdrawal stored the pre-0004 way: it is listed as
  withdrawn (`granted` false, decided at its `withdrawn_at`, source and notice unknown), never
  as never-asked, and it grants nothing. A later decision starts no earlier than that close.

```sql
-- migration: 0004_consent
-- =========================================================
-- 0004_consent — consent records: append and close only; published notices; idempotency
-- =========================================================
DROP POLICY consent_records_owner ON consent_records;
CREATE POLICY consent_owner_select ON consent_records FOR SELECT TO forma_app
  USING (user_id = app_current_user_id());
CREATE POLICY consent_owner_insert ON consent_records FOR INSERT TO forma_app
  WITH CHECK (user_id = app_current_user_id() AND withdrawn_at IS NULL);
CREATE POLICY consent_owner_close ON consent_records FOR UPDATE TO forma_app
  USING (user_id = app_current_user_id() AND withdrawn_at IS NULL)
  WITH CHECK (user_id = app_current_user_id() AND withdrawn_at IS NOT NULL);
REVOKE UPDATE, DELETE ON consent_records FROM forma_app;
GRANT UPDATE (withdrawn_at) ON consent_records TO forma_app;

-- NOT VALID: new and changed rows only; rows from before 0004 are kept as recorded.
ALTER TABLE consent_records
  ADD CONSTRAINT consent_records_closed_after_decided
    CHECK (withdrawn_at IS NULL OR withdrawn_at >= granted_at) NOT VALID,
  ADD CONSTRAINT consent_records_notice_version_format
    CHECK (withdrawn_at IS NOT NULL
           OR notice_version ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}\.[0-9]{1,4}$') NOT VALID;

-- Published consent notices: owner-written, immutable, read by the API.
CREATE TABLE consent_notice_versions (
  purpose       text NOT NULL CHECK (purpose IN ('memory','health_data','voice_processing','transcript_retention',
                  'cloud_image_processing','physique_photos','notifications','alarms','voip_calls','call_recording',
                  'healthkit','calendar','model_improvement','ai_provider_sharing')),
  version       text NOT NULL CHECK (version ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}\.[0-9]{1,4}$'),
  status        text NOT NULL CHECK (status IN ('draft','approved')),
  material      boolean NOT NULL,
  text_sha256   jsonb NOT NULL CHECK (jsonb_typeof(text_sha256) = 'object' AND text_sha256 ? 'en'),
  published_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (purpose, version)
);
CREATE OR REPLACE FUNCTION consent_notice_versions_immutable() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'published consent notices are immutable; publish a new version'; END $$;
CREATE TRIGGER consent_notice_versions_immutable BEFORE UPDATE OR DELETE ON consent_notice_versions
  FOR EACH ROW EXECUTE FUNCTION consent_notice_versions_immutable();
GRANT SELECT ON consent_notice_versions TO forma_app;

-- Idempotent replies for user writes (TRD §4.3), stored with the change they describe.
CREATE TABLE idempotency_records (
  user_id          uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  idempotency_key  uuid NOT NULL,
  operation        text NOT NULL CHECK (operation IN ('consent.change')),
  request_sha256   bytea NOT NULL CHECK (length(request_sha256) = 32),
  response_status  smallint NOT NULL CHECK (response_status BETWEEN 200 AND 599),
  response_body    jsonb NOT NULL,
  created_at       timestamptz NOT NULL,
  PRIMARY KEY (user_id, idempotency_key)
);
ALTER TABLE idempotency_records ENABLE ROW LEVEL SECURITY;
ALTER TABLE idempotency_records FORCE ROW LEVEL SECURITY;
CREATE POLICY idempotency_owner_select ON idempotency_records FOR SELECT TO forma_app
  USING (user_id = app_current_user_id());
CREATE POLICY idempotency_owner_insert ON idempotency_records FOR INSERT TO forma_app
  WITH CHECK (user_id = app_current_user_id());
GRANT SELECT, INSERT ON idempotency_records TO forma_app;
```
