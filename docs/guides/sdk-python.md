# Python SDK

**What Captain governs:** model calls from your own Python applications: same checks, budgets and records as every other channel.

## Before you start
- A **Captain key** for the application (Captain keys page). Store it in your secret store, not in code.
- The Captain SDK package from your platform team (`sdk/python` in the Captain release).

## Install
```bash
pip install stixis-captain-sdk   # or the wheel / path your platform team gives you
```

## Use
```python
from captain_sdk import CaptainClient, RefusedError
import os

captain = CaptainClient(api_key=os.environ["CAPTAIN_KEY"], base_url="{{GATEWAY_URL}}")
try:
    r = captain.chat("claude-sonnet", [{"role": "user", "content": "Hello"}], max_tokens=200)
    print(r.text, r.decision, r.request_id)
except RefusedError as e:
    print("refused:", e.code, e)
```

## Test it
1. Run the snippet. **Expected:** an answer, `decision` is `ALLOW`. **Activity** shows the request under your application.
2. `captain.usage()` shows how much budget is left.

## Keys without content checks (off by default)
An administrator can register a key for **a direct API application** or **an application using the SDK**. Captain then does not check that key's prompts and replies (no personal-data or secret detection, no masking, no risk score). Usage, budgets, rate limits, the kill switch, the model allow-list, the size limit and the evidence record still apply, and the record says the content was not checked.

- It is **off unless your platform team has switched it on** (setting `CAPTAIN_ALLOW_INSPECTION_EXEMPT_KEYS=1`) and the architecture owner has approved it. While it is off, every key is checked as usual, including keys registered earlier.
- **The setting is read when each Captain process starts.** Changing it needs a restart of every Captain gateway and admin process; it is not reloaded live. Until a process is restarted it keeps its old behaviour, so after switching it off, restart the gateways first (see runbooks.md, section 10).
- It is not available for Tier 1-2 or EU AI Act high-risk AI systems. If a system is raised to Tier 1-2 later, its keys are checked again straight away.
- **The key records what the administrator registered it for, not which program actually calls.** Captain cannot tell, so give such a key only to the application it was registered for. A key registered this way and used inside a coding tool would not be checked.
- Creating one needs an approval reference, is recorded, and raises a critical alert.
- **Rolling back the database migration that adds this (0015) permanently removes every key's registration.** Those keys then become normal, checked keys; re-registering means issuing new keys.
- The Keys page shows two different things: what a key was **registered for**, and whether its content is **checked right now**. A registered key is still checked when the setting is off or its AI system is Tier 1-2 or high-risk.
