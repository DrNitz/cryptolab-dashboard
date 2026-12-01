#!/usr/bin/env python3
"""Live local monitor for the paper engine. Open http://localhost:8767"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "libs"))
from flask import Flask, jsonify

STATE = ROOT / "local" / "state.json"
app = Flask(__name__)

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Local Paper Monitor</title>
<style>
:root{--bg:#0e1214;--panel:#161d20;--line:#263035;--text:#e6edea;--muted:#9baca6;--bull:#3fb27f;--bear:#d9595b;--amber:#d9a441}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
header{border-bottom:1px solid var(--line);padding:14px 20px}h1{font-size:1.1rem;margin:0}p{color:var(--muted);margin:4px 0 0}
main{max-width:1100px;margin:0 auto;padding:20px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-bottom:24px}
.box{background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:14px}.label{color:var(--muted);font-size:.75rem}.value{font-size:1.3rem;font-family:ui-monospace,Menlo,monospace;margin-top:4px}
h2{font-size:1rem;margin:24px 0 10px}table{width:100%;border-collapse:collapse;font-size:.82rem}th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line)}th{color:var(--muted)}.LONG{color:var(--bull)}.SHORT{color:var(--bear)}.up{color:var(--bull)}.down{color:var(--bear)}
.note{color:var(--muted);font-size:.8rem;margin-top:24px}@media(max-width:600px){main{padding:14px}table{min-width:600px}.scroll{overflow-x:auto}}
</style></head><body><header><h1>Local paper monitor</h1><p id="updated">Connecting...</p></header><main>
<div class="grid"><div class="box"><div class="label">Equity</div><div class="value" id="equity">-</div></div>
<div class="box"><div class="label">Return</div><div class="value" id="ret">-</div></div>
<div class="box"><div class="label">Open positions</div><div class="value" id="open">-</div></div>
<div class="box"><div class="label">Closed trades</div><div class="value" id="closed">-</div></div></div>
<h2>Open positions</h2><div class="scroll"><table><thead><tr><th>Pair</th><th>TF</th><th>Side</th><th>Entry</th><th>Stop</th><th>Target</th><th>Score</th></tr></thead><tbody id="pos"></tbody></table></div>
<h2>Recent decisions</h2><div class="scroll"><table><thead><tr><th>Bar</th><th>Pair</th><th>TF</th><th>Signal</th><th>Score</th><th>Why</th></tr></thead><tbody id="events"></tbody></table></div>
<h2>Recent closes</h2><div class="scroll"><table><thead><tr><th>Pair</th><th>Side</th><th>Exit</th><th>PnL</th></tr></thead><tbody id="trades"></tbody></table></div>
<p class="note">Simulation only. No real orders are placed.</p></main><script>
function row(cells){const tr=document.createElement('tr');cells.forEach(c=>{const td=document.createElement('td');td.textContent=c;tr.appendChild(td)});return tr}
function fill(id,rows){const t=document.getElementById(id);t.textContent='';if(!rows.length){t.appendChild(row(['none']));return}rows.forEach(r=>t.appendChild(row(r)))}
function load(){fetch('/state?t='+Date.now(),{cache:'no-store'}).then(r=>r.json()).then(d=>{
document.getElementById('updated').textContent='Updated '+d.updated_at+' (simulation)';
document.getElementById('equity').textContent=d.equity.toFixed(2);
document.getElementById('ret').textContent=(d.return_pct>=0?'+':'')+d.return_pct.toFixed(2)+'%';
document.getElementById('open').textContent=d.open_count;
document.getElementById('closed').textContent=d.closed_count;
fill('pos',d.positions.map(p=>[p.pair,p.tf,p.side,p.open_price.toFixed(4),p.stop.toFixed(4),p.target2.toFixed(4),p.score]));
fill('events',d.events.map(e=>[e.time,e.pair,e.tf,e.direction,e.score,(e.notes||[]).join(', ')]));
fill('trades',d.trades.map(t=>[t.pair,t.side,t.exit_reason,(t.pnl>=0?'+':'')+t.pnl.toFixed(2)]));
}).catch(()=>{document.getElementById('updated').textContent='waiting for engine'})}
load();setInterval(load,5000);</script></body></html>"""


@app.route("/")
def index():
    return PAGE


@app.route("/state")
def state():
    if not STATE.exists():
        return jsonify({"updated_at": "no state yet", "equity": 1000, "return_pct": 0,
                        "open_count": 0, "closed_count": 0, "positions": [],
                        "events": [], "trades": []})
    d = json.loads(STATE.read_text())
    equ = d.get("equity_curve") or []
    last_equity = equ[-1]["equity"] if equ else 1000
    return jsonify({
        "updated_at": d.get("updated_at"),
        "equity": last_equity,
        "return_pct": round((last_equity - 1000) / 1000 * 100, 2),
        "open_count": len(d.get("positions", [])),
        "closed_count": len(d.get("closed", [])),
        "positions": d.get("positions", [])[:20],
        "events": d.get("events", [])[-20:][::-1],
        "trades": d.get("closed", [])[-20:][::-1],
    })


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8767, debug=False)
