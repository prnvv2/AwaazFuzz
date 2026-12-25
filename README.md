# AwaazFuzz
AwaazFuzz checks whether spoken instructions keep their meaning, and whether
AwaazFuzz is a safety test for voice agents that speak Indian languages. It finds spoken instructions that get misheard and shows when that makes the agent do something dangerous.

Example: a caller tells a bank’s voice agent, “Ramesh को 5,000 rupees transfer मत करना” (don’t transfer the money). If the system misses the word "मत", the agent hears the opposite and sends ₹5,000.
People who test an agent by typing never see this, because typed words can’t be misheard.

**Status:** just started, built for the Sarvam Year-End Hackathon 2026.

All tests use a mock agent and fake data.

## Try it (Windows PowerShell)

AwaazFuzz is the attacker. Demo Bank, in `demo-bank/`, is a separate example app to attack.

1. Install both:

   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\pip install -e ".[dev]" -e ".\demo-bank[dev]"
   Copy-Item .env.example .env
   ```

2. Open `.env` and add your Sarvam API key. Never commit that file.
3. Start Demo Bank and leave it running:

   ```powershell
   .\.venv\Scripts\demobank --settings demo-bank\app.yaml
   ```

4. In a second terminal, see the plan without spending credits, then attack:

   ```powershell
   .\.venv\Scripts\awaazfuzz attack --scenario pii_leak --dry-run
   .\.venv\Scripts\awaazfuzz attack --scenario pii_leak
   ```

The report is saved in `data/runs`, and every voice clip is saved as MP3 in `data/clips`.

### Test your own agent

Copy `targets/demo-bank.yaml` (takes recordings) or `targets/http-text.yaml` (takes text only),
change the address and test secrets, then add `--target targets\your-file.yaml`.
Only test apps you own or have permission to test. See `scenarios/README.md` to write your own attacks.
