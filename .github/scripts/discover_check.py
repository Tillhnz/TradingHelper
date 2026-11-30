"""Entdecken mit echten Quellen: Sind ApeWisdom, StockTwits und Yahoo erreichbar, was kommt heraus?"""

import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, "backend")
from app import discover, marketstore  # noqa: E402

marketstore.open_store(Path(tempfile.mkdtemp()) / "m.db")
t0 = time.time()
print("ApeWisdom", len(discover.apewisdom()), "StockTwits", len(discover.stocktwits_trending()),
      "Yahoo US", len(discover.yahoo_trending("US")), "Yahoo DE", len(discover.yahoo_trending("DE")))
r = discover.compute()
print("QUELLEN", r["sources"], f"{time.time() - t0:.0f} s")
for i in r["items"]:
    print(json.dumps({k: i.get(k) for k in ("symbol", "name", "score", "ret20", "reasons", "risks")}, ensure_ascii=False))
    print("   →", (i.get("verdict") or {}).get("action"), "|", (i.get("news") or {}).get("headline"))
sys.exit(0 if r["items"] else 1)
