"""Export a sched_ppo .npz policy to JSON for lib/sched_ppo_webots.py (no numpy in Webots).

    python tools/export_ppo_json.py models/ppo_marapr33_r0/best.npz  -> best.json beside it
"""
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

for arg in sys.argv[1:]:
    src = Path(arg)
    with np.load(src) as z:
        params = {k: z[k].astype(np.float64).tolist() for k in z.files}
    dst = src.with_suffix(".json")
    dst.write_text(json.dumps({"source": str(src), "source_sha256": hashlib.sha256(src.read_bytes()).hexdigest(),
                               "params": params}) + "\n", encoding="utf-8")
    print(dst)
