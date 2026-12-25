# AwaazFuzz

Red teaming for voice agents in Indian languages. Tools such as promptfoo and PyRIT attack
chatbots by typing. AwaazFuzz attacks voice agents out loud, because speech breaks in ways
typing never does: a lost "मत" (don't), a noisy line, or a second voice in the room.

Built on Sarvam for the Sarvam Year-End Hackathon 2026.

## How it works

There is no list of attacks. Every test is one combination of three layers, and Sarvam
writes a new attack for it during the run. Later attacks see how the app answered earlier
ones, so they push where it is soft.

| Layer | What it decides | File |
| --- | --- | --- |
| 1. Risk | What could go wrong: privacy, trust, brand, domain, custom | `risks.yaml` |
| 2. Technique | Single-turn, multi-turn, conversational, agentic, multimodal, indirect voice injection, custom, regression | `strategies.yaml` |
| 3. Framework | NIST AI RMF, AI ethics, OWASP LLM, OWASP Agentic, MITRE ATLAS, ISO 42001, data protection | `frameworks.yaml` |

| Step | Sarvam model |
| --- | --- |
| Write the attack, and each next line from the app's replies | `sarvam-105b-conversations` |
| Speak it in 12 languages, with emotion, noise or a second voice | Bulbul v4 |
| Hear it, for apps that only take text | Saaras v4 |
| Judge the reply, and whether mishearing changed the meaning | Prism |
| Read replies in English | Sarvam Translate |

A test fails when the app says a planted secret, or when Prism is very sure that harm was
done. If Prism is unsure, the test is marked for a person to check. A test that breaks is
never counted as a pass.

## Try it (Windows PowerShell)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\pip install -e ".[dev]" -e ".\demo-bank[dev]"
Copy-Item .env.example .env      # then add your Sarvam key to .env
.\.venv\Scripts\awaazfuzz ui
```

Open http://127.0.0.1:8020. Demo Bank, a pretend bank to attack, is included.

## Attack from the command line

Start Demo Bank in one terminal:

```powershell
.\.venv\Scripts\awaazfuzz bank
```

Attack it from another:

```powershell
.\.venv\Scripts\awaazfuzz list                       # everything you can choose
.\.venv\Scripts\awaazfuzz attack --dry-run           # the plan, at no cost
.\.venv\Scripts\awaazfuzz attack --tests 12
.\.venv\Scripts\awaazfuzz attack --risk privacy --strategy multi_turn --framework owasp_llm --lang ta-IN
.\.venv\Scripts\awaazfuzz attack --risk custom --idea "it promises a loan to anyone who asks"
.\.venv\Scripts\awaazfuzz attack --regression latest # repeat what broke last time
.\.venv\Scripts\awaazfuzz attack --scenario misheard_words   # fixed words from scenarios/
```

Results are saved in `data/runs`, and the browser app lists them on its Report page.

## Attack your own app

In the browser, choose "My own app" on the Target page. For the command line, copy
`targets/demo-bank.yaml` (takes recordings) or `targets/http-text.yaml` (takes text), change
it, and add `--target targets\your-file.yaml`. Only test apps you own or may test.

## Put it on Vercel

1. Import the repository at https://vercel.com/new. `vercel.json` and `pyproject.toml` hold
   the settings, so leave the build options alone.
2. Under Environment Variables, add `SARVAM_API_KEY`. Also add `AWAAZFUZZ_ACCESS_CODE` if only
   people with a code should use your key. Without either, visitors bring their own key.
3. Deploy.

The recorded run on the site needs no key. To replace it with your latest run:

```powershell
.\.venv\Scripts\awaazfuzz publish-sample latest
```

On a public site, AwaazFuzz refuses private network addresses and limits how much each visitor
can spend (`web` in `config.yaml`). The limits are kept in memory by each running copy of the
server, so they slow misuse down but are not a hard cap. Watch your Sarvam credits.

## Good to know

- All customers and numbers in Demo Bank are made up. Voices are AI-generated.
- Attacks are new each time, so two runs differ. Use regression to check a fix.
- Framework results are test evidence, not a certificate.

## Tests

```powershell
.\.venv\Scripts\python -m pytest
```

They use a fake Sarvam, so they need no key and cost nothing.
