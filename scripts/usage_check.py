import os, json, requests
from pathlib import Path
r = requests.get("https://api.elevenlabs.io/v1/user/subscription",
                 headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"]}, timeout=30)
d = r.json() if r.ok else {"error": r.status_code, "text": r.text[:200]}
keep = {k: d.get(k) for k in ("tier", "character_count", "character_limit",
        "next_character_count_reset_unix", "status", "error", "text")}
Path("content/usage_check.json").write_text(json.dumps(keep, indent=2))
print(keep)
