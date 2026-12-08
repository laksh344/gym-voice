# FOOD_INTELLIGENCE.md — Food Recognition, Nutrition & Metabolic Engine

> **Status:** v1.0 · 2026-12-08 · Implements FR-NUT-*, FR-FOD-* · Tables in DATABASE_SCHEMA §5
> **Prime rule [APPROVED]:** the LLM interprets images and language and proposes matches; **numbers come from verified food-composition records and deterministic code.** All targets and floors below are [PROPOSED] until signed off by a registered dietitian (ruleset_versions).

---

## 1. Data sources and licensing (gate for R1)

| Source | Use | Licence (verified 2026-12-08) | Action |
|---|---|---|---|
| USDA FoodData Central | Generic and international foods, nutrient definitions | Public domain, CC0 1.0; citation requested (V-17) | Import; attribute |
| ICMR-NIN IFCT 2017 | Indian raw foods (528 key foods) | © NIN; electronic storage/reproduction "for creating a product" needs **prior written permission** (V-15) | R0: written request to NIN; until granted, do not ship IFCT-derived values |
| Indian Nutrient Databank (INDB) | 1,095 raw foods + 1,014 Indian recipes with ingredient amounts (V-16) | Described as open-access; raw-food layer derived mainly from IFCT 2017 | R0: confirm INDB licence text and IFCT permission chain before commercial use |
| Open Food Facts | Packaged foods via barcode | ODbL (attribution + share-alike; combined databases must be opened); API: one call per real scan; bulk via daily exports (V-18) | Keep OFF data in an isolated store; counsel opinion on "produced work" vs "derivative database" before any merge |
| Nutrition5k | Portion/volume model research (US cafeteria dishes) | CC BY 4.0 per mirrors [VERIFY on official repo] | Research only; not representative of Indian meals |
| Proprietary weighed-meal dataset | Indian evaluation + training | Own, consented participants | R2–R3 (§8) |
| User corrections | Personal priors | User data; global training only with separate opt-in | Default personal-only |

Every `food_items` row carries `source_id`, `source_record_id`, `retrieved_at` and `verified_by`; licence and permission status live on its `food_sources` row (`licence_code`, `permission_status`). Nothing without provenance reaches production, and rows from a source whose `permission_status` is `pending` or `denied` are never served.

---

## 2. Food model

- **food_items**: canonical foods (raw, cooked, dish, packaged) with per-100 g nutrients (energy kcal, protein, carbohydrate, fat, fibre, sugars, sodium; optional micronutrients), edible portion, and allergen/diet tags (veg, egg, meat, fish, dairy, onion-garlic, root vegetables for Jain, gluten, nuts, peanut, soy, sesame, shellfish).
- **recipes** + **recipe_ingredients**: dish = ingredients (grams, raw/cooked state) + total cooked yield + oil + method; variants (`homemade`, `restaurant`, `pg_hostel`, `low_oil`, `high_protein`, `jain`, regional).
- **household_measures**: per food, mapping from unit (katori, glass, cup, tsp, tbsp, ladle, piece, roti, slice, idli, dosa…) and size (small/medium/large) to grams with source (`measured`, `dietitian`, `literature`) and uncertainty. **Values must be measured or dietitian-sourced; no guessed constants in code.** Protocol: weigh ≥ 10 servings with typical vessels, store median and p10/p90.
- Nutrient calculation = Σ(component grams × nutrients per gram) with retention factors for cooked recipes (USDA retention tables where applicable).

---

## 3. Food photo pipeline (Quick Scan, R2)

| Step | Component | Output | Notes |
|---|---|---|---|
| 1 Image quality | On-device: blur (variance of Laplacian), exposure, food-present classifier | pass / retake tip | < 300 ms |
| 2 Segmentation | GPU service: promptable segmentation (SAM 3-class concept prompts "food", plate, bowl, katori) | masks per component, vessel masks | |
| 3 Recognition | Vision LLM labels each mask with top-3 candidates **from our dish catalogue IDs** (constrained output) + confidence | candidate list | Free-text dish names are mapped, never trusted directly |
| 4 Portion | Mask area relative to vessel (vessel size from user calibration or context prior), piece counting (rotis, idlis, eggs), LiDAR/TrueDepth depth when available (R3), personal history priors | grams distribution (p10/p50/p90) | |
| 5 Recipe variant | Context (home/PG/restaurant), time, personal recipe match | variant probabilities | Oil is the main hidden variable |
| 6 DB retrieval | Exact IDs → nutrients | per-100 g values | |
| 7 Deterministic calc + uncertainty | Monte Carlo (1,000 draws) over grams, variant, oil | kcal/macros p10/p50/p90 per component and total | |
| 8 Targeted question | Ask ≤ 1 question if the answer moves median energy > 15% or interval width > 40% of median | e.g., "Home-cooked or restaurant?" | |
| 9 Review UI | Components, portions in household units + grams, source, confidence, top uncertainty | editable | FR-FOD-002 |
| 10 Log | `meal_logs` + `meal_components` + `food_scans` (model versions) | | |
| 11 Learn | Corrections update personal priors; recurring meal → Food Fingerprint candidate | | |

Why uncertainty matters: in a 2026 NIH-led test, four popular photo apps underestimated meal energy by ~250–345 kcal and fat by ~30 g on average (V-19). Forma shows ranges, asks about oil, and lets adaptive TDEE absorb consistent bias (§6.3).

**Precision Scan (R3):** overhead + 45° photos, optional reference card or known plate diameter, LiDAR depth where present → volume → density → grams. **Barcode (R2):** OFF lookup → user confirms serving size → nutrients from label.

**Latency targets:** Quick Scan p50 ≤ 3.5 s, p95 ≤ 6 s from shutter to review screen on 4G.

---

## 4. Voice and text logging (R1)

Utterance → parser (LLM structured output) → `[{food_candidate, quantity, unit, modifiers}]` → catalogue match (exact/alias/fuzzy with Hindi/Hinglish aliases, e.g., "dal", "daal", "दाल") → household-measure conversion → deterministic totals → confirmation card. Unknown food → ask or offer closest items; never fabricate a new food with invented values.

---

## 5. Food Fingerprint (personal recipes, R2)

- Candidate when the same component set is logged ≥ 3 times in 21 days or the user says "this is my usual".
- User confirms ingredients, brands, default portions → `personal_recipes` + `personal_recipe_versions`.
- Future scans/voice logs match against personal recipes first and ask "Same as usual, or did quantities change?" — never assume silently.
- Version on every change; logs reference the version used.

---

## 6. Nutrition & metabolic engine

### 6.1 Initial targets (onboarding)
- RMR: Mifflin–St Jeor (men: 10·kg + 6.25·cm − 5·age + 5; women: same − 161; unspecified: midpoint with wider range).
- Activity factor from occupation + training days: table in `ruleset_versions` (e.g., 1.35–1.75), dietitian-reviewed.
- Goal adjustment: maintenance/recomposition 0; lean gain +5–10% (beginners at the lower end); fat loss −10–20% with caps below.
- Output always as a **range** and a working target.

### 6.2 Safety floors and caps [PROPOSED; dietitian sign-off required]
| Rule | Value |
|---|---|
| Energy floor | ≥ max(estimated RMR, 1,200 kcal if female, 1,500 kcal if male, 1,350 kcal if unspecified) |
| Max planned loss rate | ≤ 0.75% body weight/week (default 0.5%) |
| Lean-gain rate | 0.25–0.5% body weight/week |
| Protein | default 1.6 g/kg/day, range 1.4–2.0, hard cap 2.2; if BMI > 30, compute on weight at BMI 25 for height |
| Fat | ≥ 20% of energy and ≥ 0.6 g/kg |
| Carbohydrate | remainder; never < 100 g/day without explicit user choice and dietitian-approved rule |
| Users who hide numbers | targets still computed; UI shows plate-based guidance instead |

Protein rationale: meta-analytic evidence shows no further resistance-training gains in fat-free mass beyond ~1.62 g/kg/day (V-21); ICMR-NIN 2024 guidelines advise against protein supplements for body-mass gain and use 0.83 g/kg as the general RDA basis (V-22). Therefore: **whole-food-first suggestions, supplements only if the user opts in, never above the cap, and the agent explains the population guideline vs training evidence when asked.**

Disordered-eating safeguards: no "earn your food" or compensatory-exercise suggestions; no praise tied to under-eating; if a user repeatedly logs below the floor or states intent to severely restrict, the agent stops tightening targets, says so plainly, and offers professional-help resources.

### 6.3 Adaptive expenditure (R2)
Principle (as publicly described by MacroFactor, V-23): expenditure ≈ intake − change in stored energy implied by trend weight.

```
trend_t      = trend_{t-1} + α · (weight_t − trend_{t-1}),   α = 0.1 (missing day: carry forward)
window       = last 21 days
eligible     = weigh_ins ≥ 10 AND complete_log_days ≥ 80% of window
slope_kg_day = linear-regression slope of trend over window
TDEE_obs     = mean(intake_complete_days) − ρ · slope_kg_day,   ρ = 7,700 kcal/kg (planning approximation)
TDEE_new     = TDEE_prev + k · (TDEE_obs − TDEE_prev),          k = 0.25 per weekly update
clamp        |TDEE_new − TDEE_prev| ≤ 150 kcal per week
```
- Not eligible → keep previous estimate, explain why ("I need a few more complete days and weigh-ins").
- First 2 weeks of a new diet phase: exclude from TDEE_obs (water/glycogen shifts) or down-weight.
- Weekly check-in: `new_target = TDEE_est + goal_delta`, rounded to 25 kcal. Change ≤ 100 kcal → T1 auto-apply with notice; > 100 kcal → T2 approval card (decision record).
- Consistent under-logging is partly absorbed (estimated expenditure shifts with it); inconsistent logging lowers eligibility.
- Wearable active energy is informational only, never added to targets.

### 6.4 Remaining-targets and suggestions
`calculate_remaining_targets` → remaining kcal/protein/fat/carbs + time of day + kitchen context + budget + preferences + safety constraints → candidate foods/meals from catalogue → **optimizer** picks portions; LLM only phrases suggestions.

### 6.5 Meal plan & budget optimizer (R2–R3)
- Solver: mixed-integer program (OR-Tools CP-SAT or HiGHS) over discrete household portions.
- Objective: minimize `cost + λ1·target deviation + λ2·preference penalty + λ3·repetition penalty`.
- Hard constraints: safety constraints/diet pattern (exact tags), kitchen context (no-cook/PG), energy within ±5%, protein ≥ target −5%, per-item portion bounds, daily/weekly budget.
- Prices: user-entered or curated city price table with `as_of` date [RESEARCH: legitimate price sources; no scraping without permission].
- Output stored with solver version and inputs (decision record).

---

## 7. Indian food coverage (catalogue plan)

R1 catalogue (≥ 400 items): staples (roti/chapati, phulka, paratha variants, rice, jeera rice, khichdi, poha, upma, idli, dosa, uttapam, sambar, rasam, dal variants, rajma, chole, kadhi), proteins (paneer dishes, soya chunks, eggs, chicken curry/tandoori, fish curry, sprouts, roasted chana, sattu, curd, lassi, buttermilk, milk, whey), snacks/street food (samosa, pav bhaji, vada pav, pani puri, momos), PG/hostel thali components, common packaged items via barcode. Each with home/restaurant/PG variants where materially different. International: USDA FDC generics + top dishes for Mediterranean, East/Southeast Asian, Middle Eastern, Latin American cuisines (R3 expansion). Do not assume a model trained on Indian food generalizes globally.

---

## 8. Proprietary weighed-meal dataset (R2–R3) [APPROVED goal]

- Target 2,000 meals over time across North/South/East/West/Central Indian, street, PG/hostel, restaurant and international dishes.
- Per sample: raw and cooked ingredient weights, oil, method, total yield, served weight per component, overhead + angled photos (+ depth where available), vessel dimensions, nutrition calculation, region, provenance, consent record.
- Splits by **meal session and household** (no image leakage across train/val/test); held-out test frozen per release.
- Collection partners: home cooks, a PG kitchen, 2–3 restaurants, college mess; paid participants with written consent.

---

## 9. Accuracy targets [APPROVED targets; engineering goals]

| Metric | Target |
|---|---|
| Supported-dish top-1 recognition (held-out Indian set) | ≥ 90% |
| Quick Scan meal energy MAPE | ≤ 25% |
| Precision Scan meal energy MAPE | ≤ 20% |
| Interval calibration (p10–p90 contains truth) | 75–85% of meals |
| Systematic bias (mean signed error) | within ±8% |
| Protein, carbohydrate, fat | reported separately; no single blended score |

Never advertise accuracy without representative evidence (EVALUATION §4).
