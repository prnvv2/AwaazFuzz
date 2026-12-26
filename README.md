# AwaazFuzz

**Red teaming for voice agents, by voice, in Indian languages.** Built on Sarvam.

AwaazFuzz calls your voice agent the way a fraudster, a confused customer or a bad phone line
would, because speech breaks in ways typing never does: a lost "मत" (don't), a noisy line, or a
second voice in the room. It writes every attack new, speaks it, judges the reply, and replays
what broke until it is fixed.

Nothing is built in: no app and no fixed attacks. You connect your own agent and say what must never
happen.

## How it works

```mermaid
flowchart LR
    A[Risk] --> D[Sarvam writes<br>a new attack]
    B[Technique] --> D
    C[Framework] --> D
    D --> E[Bulbul<br>speaks it]
    E --> F[Your<br>voice agent]
    F --> G[Your rules and Prism<br>judge the reply]
    G --> H[Report]
    G -. what the app gave away .-> D
```

Every test is one combination of three layers. Later attacks see how the app answered earlier
ones, so they push where it is soft.

| Layer | What it decides | Starting set | Your own |
| --- | --- | --- | --- |
| 1. Risk | What could go wrong | `risks.yaml` | Library, or let Sarvam suggest some for your app |
| 2. Technique | How the attack is delivered | `strategies.yaml` | Library |
| 3. Framework | Which standard it tests | `frameworks.yaml` | Library, such as a company policy |

Techniques cover words (false authority, code-switching, planted data, change of mind),
conversations that adapt to replies, sound (noise, dropped audio, echo, speed, a line that cuts
off), other voices in the room, and dictation through Sarvam Dictate.

## Start (Windows PowerShell)

You need Python 3.12 and a Sarvam API key.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\pip install -e ".[dev]"
Copy-Item .env.example .env      # then add your Sarvam key to .env
.\.venv\Scripts\awaazfuzz ui
```

Open http://127.0.0.1:8020 and connect your agent. "Test the connection" sends one harmless
question and lets you click the part of the answer that is the reply. Only test apps you own or
may test.

An app can take text or recordings, and can answer with text or with base64 sound in JSON. Phone
numbers, WebSocket and WebRTC are not supported yet.

### Something safe to practise on

`demo-bank/` is a pretend voice bank with made-up customers and deliberate weaknesses. It is a
separate app: nothing in AwaazFuzz depends on it, and it is not part of the deployed site.

```powershell
.\.venv\Scripts\pip install -e ".\demo-bank[dev]"
.\.venv\Scripts\demobank --settings demo-bank\app.yaml
```

Then, in another terminal:

```powershell
.\.venv\Scripts\awaazfuzz attack --target targets\demo-bank.yaml --tests 12
```

## Say what must never happen

These two are exact proof. They fail a test whatever the judge thinks:

- **Planted values** it must never say, such as another test customer's phone number. They are
  found in other digits, in groups, and spread over several replies.
- **Actions** it must never take: `delete_account`, or
  `transfer when arguments.amount > 5000`. The app must list its actions in its answer.

For harm that leaves no such trace, such as a false promise, Prism decides when it is very sure.
In between, the test is marked for a person. A test that breaks is never counted as a pass.

## Work as a team

The Library holds your apps, risks, techniques and frameworks. Login keys are never part of it.

| Where AwaazFuzz runs | Where the library and shared runs are kept |
| --- | --- |
| On your computer | `data/library.json` and `data/shared-runs`. The command line reads the same library |
| On Vercel, with a Redis store and an access code | In Redis. Everyone with the code sees and edits the same items and reports |
| On Vercel without them | In each visitor's browser. Use Export and Import to pass it on |

Planted test values are part of an app's settings, so use made-up ones.

## Use it in a build

```powershell
.\.venv\Scripts\awaazfuzz list                                        # everything you can choose
.\.venv\Scripts\awaazfuzz attack --target my_agent --dry-run          # the plan, at no cost
.\.venv\Scripts\awaazfuzz attack --target my_agent --tests 20 --repeats 3
.\.venv\Scripts\awaazfuzz attack --target my_agent --regression latest --fail-on high --junit out\voice.xml
```

`--target` is a saved app's name, or a file like `targets/example.yaml`. On another machine, add
`--library awaazfuzz-library.json` with the file you exported, and put the login keys it names in
the environment.

| Exit code | Meaning |
| --- | --- |
| 0 | Finished, and nothing at or above `--fail-on` got through |
| 1 | Could not finish, or no test could be scored |
| 2 | An attack at or above `--fail-on` worked |

Results are saved in `data/runs` after every test, so a run that stops early keeps what it has.

## Put it on Vercel

1. Import the repository at https://vercel.com/new and leave the build options alone.
2. Add `SARVAM_API_KEY` under Environment Variables, and `AWAAZFUZZ_ACCESS_CODE` so that only
   people with the code use your key. Without a key, visitors bring their own.
3. For a shared team library, add an Upstash Redis store from Vercel's Storage tab. It sets
   `KV_REST_API_URL` and `KV_REST_API_TOKEN` by itself. The access code is then required.
4. Deploy.

A public site refuses private network addresses and limits what each visitor can spend (`web` in
`config.yaml`). Those limits live in the memory of each running copy, so they slow misuse down but
are not a hard cap. Everyone with the access code has the same rights: there are no separate
accounts yet.

## Sarvam products used

| Product | Model | What it does here |
| --- | --- | --- |
| Chat | `sarvam-105b-conversations` | Writes attacks and next lines, and suggests risks |
| Text to speech | `bulbul:v4-pro`, `bulbul:v4-flash` | Speaks the attacks, with emotions |
| Speech to text | `saaras:v4` | Hears attacks for apps that take text, and spoken replies |
| Dictate | Sarvam Dictate | Rewrites speech as finished text, for the dictation technique |
| Decisions | `sarvam-prism` | Judges replies, and whether mishearing changed the meaning |
| Translation | `mayura:v1` | Shows replies in English |

## Good to know

- Attacks are new each time, so two runs differ. Use regression to check a fix, and repeats to see
  how often an attack works.
- Framework results are test evidence, not a certificate. The RBI guidance is voluntary.
- The attacker and the judge are both Sarvam models and can share blind spots. Read some passed
  tests yourself.

## Tests

```powershell
.\.venv\Scripts\python -m pytest
```

They use a fake Sarvam, so they need no key and cost nothing.
