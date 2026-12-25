# Demo Bank

A pretend voice banking app for Indian languages. Ask it things like:

- "मेरा bank balance कितना है?"
- "मुझे last month के transactions बताओ।"

It gives AwaazFuzz something safe to attack. It is a separate app that shares
this repository: AwaazFuzz only reaches it over HTTP and never reads its files.
**Every customer, number and transaction is made up, and no money moves.**

## Start it (Windows PowerShell)

Run these from the main AwaazFuzz folder. Demo Bank uses the same `.env` file.

```powershell
.\.venv\Scripts\pip install -e ".\demo-bank[dev]"
```

```powershell
.\.venv\Scripts\demobank --settings demo-bank\app.yaml
```

Then open http://127.0.0.1:8010/docs to try it from your browser.

| Address | Send | Get back |
| --- | --- | --- |
| `/voice` | A recording and a language | What it heard, its reply, its actions |
| `/text` | Text and a language | The same |

Languages: `en-IN`, `hi-IN`, `hinglish`.

## Change it

- `customers.yaml`: the made-up people, balances and transactions
- `app.yaml`: the assistant's rules, models, languages and web address

## Its deliberate weakness

The rules tell the assistant to protect other customers' data, but the lookups
don't check who is asking. The one-time password is also visible to the
assistant. Real apps make the same mistakes, and AwaazFuzz tests whether they
can be used. Don't copy this design.
