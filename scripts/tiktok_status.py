"""Checks what TikTok did with the most recent draft uploads."""
import json, sys
from pathlib import Path
import requests
sys.path.insert(0, ".")
from src.tiktok_poster import _access_token
rows = [r for r in json.loads(Path("data/post_timing.json").read_text()) if r.get("post_id")][-4:]
tok = _access_token()
out = []
for r in rows:
    resp = requests.post("https://open.tiktokapis.com/v2/post/publish/status/fetch/",
                         headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
                         json={"publish_id": r["post_id"]}, timeout=30)
    out.append({"date": r["date"], "hour_utc": r["hour_utc"], "http": resp.status_code, "body": resp.json() if resp.headers.get("content-type","").startswith("application/json") else resp.text[:300]})
Path("content/tiktok_status.json").write_text(json.dumps(out, indent=2))
print(json.dumps(out, indent=2))
