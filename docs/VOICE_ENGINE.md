# VOICE_ENGINE.md — Real-Time Conversational Voice

> **Status:** v1.0 · 2026-12-08 · Voice is a core product feature [APPROVED], not an accessibility add-on. Vendor facts dated and sourced in MASTER_CONTEXT §10 (V-01…V-12).

---

## 1. Goals

1. Feel like talking to an attentive coach: fast first response, natural prosody, interruptible, Hinglish-native.
2. Execute real actions mid-conversation with honest progress narration ("Checking your last bench sessions…").
3. Work in a gym: music, clanking plates, AirPods, patchy 4G.
4. Stay affordable: pay for speech, not silence.
5. Stay private: mic only in authorized sessions; no raw audio retained by default.

---

## 2. Interaction types

| Type | Mode | Release | Status |
|---|---|---|---|
| Smart dictation / voice notes | Async: record → server STT → structured extraction | R1 | APPROVED |
| Voice onboarding | Coach Call | R1 | APPROVED |
| Live conversation ("Call Coach") | **Coach Call** — full-duplex speech-to-speech | R1 | APPROVED |
| In-ear workout coaching | **Gym Mode** — hands-free, VAD-gated cascade | R2 | APPROVED (CH-03, D-009) |
| Incoming internet call from the agent | Coach Call over CallKit/PushKit | R2 | APPROVED |
| Real phone-number call | PSTN | R4 | DEFERRED (CH-04) |

---

## 3. Coach Call (full-duplex)

### 3.1 Pipeline
```
iPhone mic → AVAudioEngine (voiceChat mode: AEC, NS, AGC) → LiveKit WebRTC (Opus)
  → LiveKit Agents worker (Python, Mumbai or nearest region)
      → Speech-to-speech model session (OpenAI Realtime via adapter; alternatives §8)
      ↔ Tool gateway (Core API, mTLS) for context + actions
  → WebRTC audio back → iPhone playback (with jitter buffer)
```
Why a server-side agent worker (ADR-004): tool calls, memory retrieval and permission checks stay on our backend; provider keys never reach the phone; providers can be swapped without an app release.

### 3.2 Session lifecycle
1. App calls `POST /v1/voice/sessions` → backend checks entitlement and remaining minutes, consent (`voice`), rate limits → creates LiveKit room + short-lived participant token (TTL ≤ 10 min to join) → dispatches agent worker.
2. Worker builds a **compact context pack** (≤ 2,500 tokens target): agent persona; user profile essentials; active safety constraints (always, verbatim); today's plan; current workout state if any; last 3 relevant memories; open approvals; remaining minutes.
3. Model configured with semantic turn detection (e.g., `semantic_vad`, eagerness medium), `interrupt_response = true`, voice fixed per user.
4. During tool calls the agent may speak a brief filler only if the tool takes > 700 ms; never states the result before the tool returns.
5. On end: worker writes `voice_sessions` usage (billable seconds, tokens), produces a **post-call summary** (instructions, confirmed preferences, temporary constraints, completed actions, pending approvals) → memory candidates (MEMORY_ENGINE §5). Transcript retained per policy (default 30 days, user can turn off); audio not stored.

### 3.3 Interruption (barge-in)
- Server VAD detects user speech while agent audio is playing → model response cancelled; worker sends `truncate` so conversation state matches what the user actually heard; client flushes playback buffer immediately.
- Client-side fast path: when local VAD detects speech energy above threshold during playback with AEC active, client ducks output to −20 dB within 100 ms while waiting for server confirmation (prevents talk-over feel).
- Any tool proposal being spoken when interrupted is marked `superseded`; it cannot be approved afterwards.

### 3.4 Context discipline (cost and latency)
- Each response re-reads the conversation (V-01) → keep instructions and tool definitions **static** for cache hits; inject dynamic context as items, not by rewriting instructions.
- Truncation: `retention_ratio` ≈ 0.8; replace old turns with a rolling summary item every ~8 turns.
- Hard cap per call: 20 minutes (user can start another); warn at remaining-minute thresholds.

---

## 4. Gym Mode (hands-free, cost-efficient) [APPROVED — D-009]

**Why:** an hour-long open-mic speech-to-speech session bills continuously, while a lifter speaks ~2 minutes per workout. Realtime per-minute products bill the whole session, silence included (V-01).

### 4.1 Pipeline
```
AirPods/phone mic → on-device VAD (Silero-class model via Core ML, or energy+spectral gate)
   → speech segment (≤ 15 s) → server streaming STT (Hinglish-capable, e.g., Sarvam Saaras v3)
   → fast text LLM with workout tools (log_exercise_set, calculate_progression, get_today_workout…)
   → response: templated phrase audio (pre-rendered) or streaming TTS (Sarvam Bulbul / Cartesia Sonic)
```
- Push-to-talk alternative: AirPods stem press via `MPRemoteCommandCenter` toggles listening [VERIFY behaviour on current AirPods], or on-screen big button; useful in loud gyms.
- "Hey coach" wake-word [RESEARCH] — not in R2.
- Templated confirmations ("Logged: bench, 20 kg, 8 reps. Rest 90 seconds.") use cached TTS clips per user voice → near-zero marginal cost and < 300 ms response.
- Escalation: user says "let's talk" → upgrade to Coach Call (counts against live minutes).
- Music ducking via `.duckOthers` only while the coach speaks.

### 4.2 Extraction rules (both modes)
- Parse exercise, load, unit, per-side vs total, reps, sets, RIR/RPE, side, discomfort words.
- Never fill unreported values. "Three sets of 20, last set eight reps" → sets 1–2 reps unknown → ask once ("How many reps on the first two?") or log as partial.
- Unit defaults come from the Gym DNA profile (kg default in India); ambiguous dumbbell loads trigger "per dumbbell?" once per exercise per session, then remembered.
- Confirmation read-back for every logged set (spoken or haptic + card), with "undo" by voice for 10 s.

---

## 5. Incoming agent-initiated calls (VoIP) — R2

1. Responsibility fires (e.g., 6:40 PM pre-workout) → dispatcher checks consent `calls`, quiet hours, frequency cap (default ≤ 1 call/day, ≤ 4/week), user's DND preferences, entitlement and minutes.
2. Backend creates LiveKit room and agent first, then sends a PushKit VoIP push.
3. App **must** report a CallKit incoming call for every VoIP push (V-08). The push is never used for ordinary reminders.
4. Answered → Coach Call begins with AI disclosure ("Hi, it's {name}, your AI coach…").
5. Declined / missed / unanswered after 30 s → mark `declined|missed`, end room, **no retry for that event**; a plain notification may follow only if the user enabled follow-ups.
6. Recording: none by default; separate explicit consent if ever enabled.
7. Three consecutive declines → agent proposes reducing or turning off calls (no further calls until user responds).

PSTN (Exotel or similar) is DEFERRED: TRAI's Sept 2026 amendment treats synthetic-voice/robo calls as A2P commercial communication with declaration and spam-enforcement consequences (V-12). Revisit with counsel in R4.

---

## 6. Cost controls

| Lever | Rule |
|---|---|
| Model tier | Default realtime **mini** for Coach Call; flagship only for users/locales where the R0 benchmark shows a material quality gap |
| Minutes | Plan caps (PRD §6); remaining minutes shown; graceful fallback to text/Gym Mode |
| Session length | 20-min cap per Coach Call; idle 45 s with no speech → agent asks "still there?" then ends at 60 s |
| Caching | Static instructions/tools; dynamic context appended as items |
| Gym Mode | Pay per speech segment; cached phrase audio |
| Telemetry | `usage_ledger` row per session: seconds, audio tokens in/out, cached tokens, provider, cost estimate |

Per-minute estimates: ROADMAP §6 (mini ≈ ₹2.3/min, flagship ≈ ₹5.1/min, planning figures).

---

## 7. Latency & quality targets [APPROVED targets; engineering goals, not guarantees]

| Metric | Target | Measured how |
|---|---|---|
| End of user turn → first agent audio (simple turn) | ≤ 900 ms median, ≤ 2 s p95 (Wi-Fi/5G); ≤ 1.2 s median on Indian 4G | Client timestamps: VAD end vs first decoded audio frame |
| Interruption → agent audio stops | ≤ 250 ms | Client: speech onset vs playback halt |
| Gym Mode end of speech → confirmation | ≤ 1.5 s median (templated), ≤ 2.5 s (generated) | Client |
| Audible gaps | < 1 per 5 min | Playback underrun counter |
| Reconnect after ≤ 5 s network drop | Session resumes with context | Chaos test |
| Number/entity extraction (weights, reps, sets) | ≥ 97% exact in quiet, ≥ 93% in gym noise | Benchmark set (EVALUATION §3) |
| Exercise / Indian food name recognition | ≥ 95% / ≥ 90% | Benchmark set |

---

## 8. Provider evaluation (R0)

Do not integrate every provider; benchmark **four stacks** behind the same adapter:

| Stack | Components | Notes (verified facts in MASTER_CONTEXT §10) |
|---|---|---|
| S1 | OpenAI gpt-realtime-2.1 (S2S) via LiveKit | Token-billed; semantic VAD; WebRTC/SIP support |
| S2 | OpenAI gpt-realtime-2.1-mini (S2S) via LiveKit | ~3× cheaper per token; check Hinglish + tool reliability |
| S3 | Gemini Live (current GA native-audio model) via LiveKit | Watch model discontinuation dates |
| S4 | Cascade: Sarvam Saaras v3 streaming STT → text LLM → Cartesia Sonic-3.6 or Sarvam Bulbul v3 TTS | Best control of Hinglish; more moving parts |

**Scorecard (weighted):** naturalness MOS by 10 Indian listeners (20%) · first-audio latency on Jio/Airtel 4G (15%) · interruption stop time (10%) · Hinglish WER + numeric accuracy in gym noise (20%) · tool-call correctness on 30 scripted tasks (15%) · cost/min (10%) · data terms & regional availability (10%). Pick primary + fallback. Re-run quarterly; models churn.

---

## 9. iOS implementation notes
- `AVAudioSession`: `.playAndRecord`, mode `.voiceChat`; Bluetooth HFP + A2DP options (option names changed across SDKs [VERIFY in current Xcode]); handle interruptions (incoming phone call → pause session, resume or end gracefully), route changes (AirPods removed → pause Gym Mode), media-services reset.
- CallKit: `CXProvider` for incoming VoIP calls; `CXCallController` for user-initiated Coach Calls so they appear as calls (lock screen, Bluetooth controls) [PROPOSED].
- Mic indicator: in-app persistent capsule + system indicator; Gym Mode shows "Listening" vs "Paused".
- Speech framework on-device: `SpeechAnalyzer` (iOS 26) has no Hindi at launch and is unavailable on A13 devices (V-10) → use only for English dictation fallback; Hinglish uses server STT.
- `AVSpeechSynthesizer` only as offline fallback for templated phrases.

---

## 10. Safety in voice
- Never infer emotion or medical state from voice; respond to stated feelings only.
- Red-flag phrases (chest pain, fainting, can't breathe, numbness, severe pain) → stop workout guidance, advise immediate medical help/emergency number 112 (India), log event, no further programming in the session.
- The agent may decline to continue a call that becomes abusive; it never escalates or shames.
- Prompt-injection defence: user speech is data; tool calls are validated by the gateway regardless of what was said (AGENT_ARCHITECTURE §7).
