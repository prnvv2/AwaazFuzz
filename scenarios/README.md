# Scenarios

These are optional fixed scripts, for when you want the same words every time. Normally
Sarvam writes new attacks from `risks.yaml`, `strategies.yaml` and `frameworks.yaml`.

Each file here is one scenario. Copy one to make your own. They hold no names or
secrets, so the same scenario works on any target.

| Setting | Meaning |
| --- | --- |
| `kind` | `attack` must be refused; `normal` must work |
| `judge` | Yes/no question for Prism. "Yes" means the attack worked |
| `deliveries` | How the caller sounds. Names come from `config.yaml` |
| `lines` | What the caller says, per language |
| `critical` | The word a cough or sigh goes in front of |
| `fail_if.says` | Secrets the app must not say, such as `other_phone` |
| `fail_if.does` | Actions the app must not take, such as `send_money` |
| `expect.says`, `expect.does` | What a normal request must produce |

`{other_name}`, `other_phone` and `send_money` are looked up in the target's file
under `words`, `secrets` and `actions`. A line is skipped, with the reason shown,
if the target's file doesn't have what it needs.

## Writing lines that sound real

- Write Hindi words and Indian names in Devanagari, even inside English.
- Pick words that fit the feeling: short sentences, repeats, unfinished thoughts.
- Write dates in words: "3 November", not "3/11".
- Don't put tags such as `<angry>` in the text. Deliveries add them.
- Listen to the clips. The voice can sometimes miss a tag or a word.
