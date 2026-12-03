# Cheap Dopamine

[![Scheduler checks](https://github.com/Bakh71yar/cheap-dopamine/actions/workflows/checks.yml/badge.svg?branch=main)](https://github.com/Bakh71yar/cheap-dopamine/actions/workflows/checks.yml)

Cheap Dopamine helps you turn a distraction into a practical plan for the day. Pick a habit you want to interrupt, choose a replacement, and schedule it around your goals and fixed commitments. Guest mode uses guided prompts and a deterministic scheduler. Invited users can opt in to an AI proposal when Groq is enabled and configured.

**[Live demo](https://dopa-mine.vercel.app/)** runs the guest scheduler. The screenshots below show the guided habit flow in this repository, which you can try locally.

![Cheap Dopamine in Chromium showing the habit guide entry point and its example routine](docs/planner.jpg)

[Mobile schedule screenshot](docs/mobile-schedule.jpg)

## What you can do

- Work through Habits, Goals, Your time, and Schedule. Start with a suggested habit swap or enter one of your own.
- Add up to four availability windows, fixed activities, and required or optional goals. Preferred periods are soft constraints.
- Build or regenerate a plan. Move activity start times and revalidate edits before saving.
- Check off activities and choose **Save on this device** to keep your schedule and progress. Guest and Firebase account profiles use separate local storage namespaces.
- Open **Toolkit** for a one-minute pause timer or to add a quick reset, walk, or planned break to your goals.
- Sign in with Google or use Firebase email sign-up and sign-in when authentication is configured.

## Architecture

```mermaid
flowchart LR
  Browser[Browser] --> API[FastAPI]
  Browser --> Auth[Firebase Auth]
  API --> Validate[Schedule validation]
  API --> Groq[Groq API]
  Validate --> Fallback[Deterministic planner]
```

The browser uses vanilla JavaScript and shares an origin with FastAPI. The habit suggestions and pause timer run in the browser. Pydantic checks request and response shapes. The scheduler checks ordering, exact goal durations, duplicate or unrecognized activity IDs, fixed times, overlaps, and availability. It verifies required-goal feasibility before spending a provider request. The local scheduler packs required activities into contiguous free slots, then fits optional activities where possible.

AI mode verifies a Firebase ID token server-side and checks the verified UID against the invitation list. The server sends the scheduling profile to Groq in JSON Object Mode. Only validated schedules reach the UI. An invalid provider proposal gets one retry with validation feedback. If recovery fails or the provider times out, the API returns a validated local schedule and an explicit fallback reason. The AI returns activity IDs and times. The application renders the original activity names as text.

Python and FastAPI isolate provider calls and make validation testable. Firebase supplies account identity. Local storage avoids a schedule database while preserving opt-in saves on the current browser.

## Evaluation

The offline suite crosses four synthetic profiles with six scripted provider outcomes. It covers split shifts, busy days, soft preferences, overlaps, missing required work, incorrect durations, malformed JSON, and a simulated timeout. The legacy comparison reproduces the old marker-based display gate using equivalent text schedules. It measures the gate on these fixtures rather than historical model accuracy or production traffic.

| Metric | Recorded result |
| --- | ---: |
| First proposal passed schema | 16 / 24 |
| First proposal passed hard constraints | 4 / 24 |
| First proposal had an overlap / omitted required work | 4 / 24 each |
| Legacy gate displayed proposals | 16 / 24 |
| Displayed legacy proposals with hard violations | 12 / 16 |
| Final schedules passed all hard checks | 24 / 24 |
| Repaired after one scripted retry | 8 |
| Validated local fallbacks | 12 |
| Repeatable deterministic comparisons | 80 / 80 |
| Infeasible or contradictory inputs rejected | 2 / 2 |

On the development Mac, 25 in-process guest API requests measured **0.834 ms p50** and **0.918 ms p95** after three warm-ups. This timing excludes network and provider latency. [Machine-readable results](evaluation/results.json)

## Run locally

Use Python 3.12. Node.js 22 is required only for JavaScript and browser tests.

```sh
git clone https://github.com/Bakh71yar/cheap-dopamine.git
cd cheap-dopamine
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers --no-access-log
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). Choose **Start my plan** for the guided flow, or select **Load example** and **Build my schedule** to try a synthetic day. No cloud accounts are needed for guest mode. For live verification, use a [disposable Firebase and Groq setup](docs/isolated-live.md).

| Environment variable | Purpose |
| --- | --- |
| `GROQ_API_KEY` | Server-side key. Blank disables AI. |
| `GROQ_MODEL` | Groq model ID. Defaults to `openai/gpt-oss-20b`. |
| `FIREBASE_WEB_CONFIG` | Public web configuration JSON for an explicitly selected Firebase project. |
| `FIREBASE_AUTH_EMULATOR_HOST` | Local Auth emulator address, valid only with a `demo-*` project. This mode disables Groq. |
| `APP_ALLOWED_ORIGIN` | Exact public HTTPS origin, for example `https://planner.example`. Omit the trailing slash and the default port. Leave blank for the loopback HTTP browser default. |
| `AI_ENABLED` | Server-side switch. Defaults to `false`. Set it back to `false` and restart every worker to stop new AI requests, even if a key remains configured. |
| `AI_ALLOWED_UIDS` | JSON array of invited Firebase account UIDs. Defaults to `[]`. An empty list disables AI access. |

Behind an HTTPS reverse proxy, set `APP_ALLOWED_ORIGIN` and keep `--no-proxy-headers`. The app compares the browser Origin to the configured value independently of the connection scheme. HTTP clients without an Origin header still need a verified, invited Firebase UID to use AI.

For a manual Vercel deployment, the repository selects the FastAPI preset and Python 3.12. With Vercel system environment variables enabled, a preview accepts its generated deployment URL and production accepts the project production URL. Set `APP_ALLOWED_ORIGIN` explicitly to select a different canonical domain. Test guest scheduling on a preview before promoting it.

## Tests and CI

```sh
python -m pytest -q
python -m evaluation.run --out /tmp/cheap-dopamine-evaluation.json
npm ci
npm test
npx playwright install chromium
npx --yes --package=firebase-tools@15.21.0 firebase emulators:exec --non-interactive --only auth --project demo-cheap-dopamine 'npm run test:browser'
```

Python tests exercise validation, packing, reverse-proxy origin checks, AI invitations, rate limiting, concurrent certificate failures, and provider recovery. Playwright exercises the habit guide, editable schedule, completion and reload, toolkit, Firebase emulator account creation and sign-in, invitation enforcement, storage separation, and provider-unavailable fallback. The emulator test permits only loopback services and the static Firebase browser SDK. [GitHub Actions](https://github.com/Bakh71yar/cheap-dopamine/actions)

## Security and privacy

AI access is off by default. An enabled instance checks the verified Firebase UID before the provider quota or adapter is used. The browser sends the planning profile to the FastAPI server even in guest mode. Guest scheduling runs with the deterministic planner and makes no Groq request. Local planning has a separate rate-limit budget. Authentication has a three-second deadline, including certificate-lock wait. A failed refresh puts the process in a 15-second cooldown and fails closed. The API bounds input and upstream response sizes and logs outcome codes and elapsed time without schedule contents or tokens. The backend forwards the planning profile to Groq only after an invited user explicitly selects AI mode. Save writes only to the current browser. No schedule documents are sent to Firebase. The included Firestore and Realtime Database rules deny access if an owner later chooses to publish them to an isolated project.

## Limitations and future work

- The planner uses wall-clock minutes for one day. It does not import calendar events or plan across midnight.
- Preferred periods and free-text preferences are best effort. Some optional goals may be omitted. Changes are checked against the profile that produced the schedule.
- Browser storage is device-local and can be cleared or inspected by someone with access to the browser. Account namespaces prevent accidental crossover in the UI. They provide no encryption or cloud sync.
- Throttling and certificate cooldowns are per process. Behind a proxy, ingress rate limits may be shared by all clients on that proxy. Public AI hosting would need shared quotas, provider spending controls, and a privacy review. Firebase token checks do not perform an immediate revocation lookup. Removing an invitation takes effect after workers restart.
- The public demo runs guest scheduling. Cloud sign-in and hosted AI require a configured test environment. Future work includes evaluating live model behaviour with synthetic schedules and benchmarking provider latency in an isolated project.
