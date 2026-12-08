import os, json, requests
from pathlib import Path
h = {"xi-api-key": os.environ["ELEVENLABS_API_KEY"]}
out = {}
r = requests.get("https://api.elevenlabs.io/v2/voices", headers=h, params={"search": "Jacob", "page_size": 50}, timeout=30)
out["v2_status"] = r.status_code
if r.ok:
    out["voices"] = [{"name": v.get("name"), "voice_id": v.get("voice_id"), "category": v.get("category")}
                     for v in r.json().get("voices", [])]
else:
    out["v2_error"] = r.text[:300]
    r = requests.get("https://api.elevenlabs.io/v1/voices", headers=h, timeout=30)
    out["v1_status"] = r.status_code
    if r.ok:
        out["voices"] = [{"name": v.get("name"), "voice_id": v.get("voice_id"), "category": v.get("category")}
                         for v in r.json().get("voices", []) if "jacob" in (v.get("name") or "").lower()]
    else:
        out["v1_error"] = r.text[:300]
Path("content/usage_check.json").write_text(json.dumps(out, indent=2))
print(out)
