"""Fetch historical Fear & Greed data from Alternative.me (daily, 2018-present)."""
import json, urllib.request, csv
from pathlib import Path

OUT = Path("/home/local-ai/Desktop/vultr/sim/fear_greed_history.csv")

def fetch_fng(limit=0):
    """limit=0 = all available data from Alternative.me API."""
    url = f"https://api.alternative.me/fng/?limit={limit}&format=json"
    req = urllib.request.Request(url, headers={"User-Agent": "v14-tester/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        payload = json.loads(r.read().decode())
    data = payload.get("data", [])
    data.sort(key=lambda d: d["timestamp"])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "value", "classification"])
        for d in data:
            w.writerow([d["timestamp"][:10], int(d["value"]), d["value_classification"]])
    print(f"Wrote {len(rows := [(d['timestamp'][:10], int(d['value']), d['value_classification']) for d in data])} daily FNG rows to {OUT}")

if __name__ == "__main__":
    fetch_fng()
