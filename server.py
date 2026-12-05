import json, os, hashlib, time, math, urllib.request, threading
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from solders.keypair import Keypair
from solders.pubkey import Pubkey
from solders.system_program import transfer, TransferParams
from solders.instruction import Instruction, AccountMeta
from solders.message import Message
from solders.transaction import Transaction
from solders.hash import Hash

RPC = os.environ.get("SOLANA_RPC", "https://api.devnet.solana.com")
DIR = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("SITEPAY_DATA", os.path.expanduser("~/sitepay-data"))
os.makedirs(DATA, exist_ok=True)
KEYF = os.path.join(DATA, "treasury.json")
STATEF = os.path.join(DATA, "state.json")
MEMO = Pubkey.from_string("MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr")
LAMPORTS_PER_GBP = 10_000  # demo scale: £1 = 0.00001 SOL
lock = threading.Lock()

if not os.path.exists(KEYF):
    src = os.path.join(DIR, ".treasury.json")
    k = Keypair.from_bytes(bytes(json.load(open(src)))) if os.path.exists(src) else Keypair()
    json.dump(list(bytes(k)), open(KEYF, "w"))
TREASURY = Keypair.from_bytes(bytes(json.load(open(KEYF))))

SITES = {"Riverside Flats, London": (51.5007, -0.1246), "Canal Wharf, Manchester": (53.4740, -2.2470)}
BUDGET = {"Riverside Flats, London": 1500, "Canal Wharf, Manchester": 900}

def mkworker(name, rate):
    k = Keypair()
    return {"name": name, "rate": rate, "wallet": str(k.pubkey())}

def seed():
    w = [mkworker("Tomasz Nowak", 22), mkworker("Aisha Bello", 25), mkworker("Liam O'Connor", 20)]
    S = list(SITES)
    recs = [
        {"worker": 0, "type": "hours", "date": "2026-12-01", "hours": 8, "site": S[0], "lat": 51.5009, "lng": -0.1249, "photo": True},
        {"worker": 1, "type": "hours", "date": "2026-12-01", "hours": 9.5, "site": S[0], "lat": 51.5005, "lng": -0.1244, "photo": True},
        {"worker": 1, "type": "receipt", "date": "2026-12-01", "amount": 64.20, "vendor": "Screwfix", "item": "Drill bits + fixings", "site": S[0], "lat": 51.5006, "lng": -0.1245, "photo": True},
        {"worker": 2, "type": "hours", "date": "2026-12-02", "hours": 19, "site": S[1], "lat": 53.4741, "lng": -2.2468, "photo": True},
        {"worker": 0, "type": "receipt", "date": "2026-12-02", "amount": 38.50, "vendor": "Travis Perkins", "item": "Cement bags", "site": S[0], "lat": 51.5008, "lng": -0.1247, "photo": True},
        {"worker": 0, "type": "receipt", "date": "2026-12-02", "amount": 38.50, "vendor": "Travis Perkins", "item": "Cement bags", "site": S[0], "lat": 51.5008, "lng": -0.1247, "photo": True},
        {"worker": 2, "type": "hours", "date": "2026-12-03", "hours": 8, "site": S[1], "lat": 53.4200, "lng": -2.1000, "photo": True},
        {"worker": 1, "type": "receipt", "date": "2026-12-03", "amount": 420.00, "vendor": "Toolstation", "item": "Mitre saw", "site": S[0], "lat": 51.5006, "lng": -0.1245, "photo": True},
        {"worker": 2, "type": "receipt", "date": "2026-12-03", "amount": 27.00, "vendor": "B&Q", "item": "Sealant", "site": S[1], "lat": 53.4740, "lng": -2.2470, "photo": False},
    ]
    st = {"workers": w, "records": [], "seq": 0, "jobs": [], "invoices": [], "webhook": STATE_WEBHOOK()}
    for r in recs:
        if r["type"] == "receipt" and r["photo"]:
            r["photo_data"] = receipt_svg(r)
        add_record(st, r)
    create_job(st, {"client": "Hannah Patel", "client_email": "hannah@example.com", "title": "Kitchen extension, 14 Elm Road", "site": S[0], "total": 24000}, fire=False)
    return st

STAGES = [("Deposit", 0.20, "Due on signing, before work starts (secures the slot and first materials)"),
          ("Progress payment", 0.50, "Due at the agreed milestone (e.g. structure up / first fix complete)"),
          ("Final payment", 0.30, "Due on practical completion and snagging sign-off")]

def STATE_WEBHOOK():
    try: return STATE.get("webhook", "")
    except NameError: return os.environ.get("N8N_WEBHOOK_URL", "")

def create_job(st, b, fire=True):
    jid = len(st["jobs"]) + 1
    job = {"id": jid, "client": b.get("client") or "Client", "client_email": b.get("client_email") or "", "title": b.get("title") or "Job", "site": b.get("site") or list(SITES)[0], "total": float(b.get("total") or 0), "created": int(time.time())}
    st["jobs"].append(job)
    for i, (name, pct, terms) in enumerate(STAGES):
        inv = {"id": f"INV-{1000 + len(st['invoices']) + 1}", "job": jid, "stage": name, "pct": pct, "terms": terms,
               "amount": round(job["total"] * pct, 2), "reference": str(Keypair().pubkey()), "status": "scheduled", "created": int(time.time())}
        inv["lamports"] = int(inv["amount"] * LAMPORTS_PER_GBP)
        st["invoices"].append(inv)
        if i == 0: send_invoice(st, inv, fire)
    return job

def solana_pay_url(inv, job):
    from urllib.parse import quote
    return f"solana:{TREASURY.pubkey()}?amount={inv['lamports']/1e9:.9f}".rstrip("0") + f"&reference={inv['reference']}&label={quote('SitePay')}&message={quote(inv['stage'] + ' - ' + job['title'])}&memo={quote(inv['id'])}"

def send_invoice(st, inv, fire=True):
    if inv["status"] != "scheduled": return
    inv["status"] = "sent"; inv["sent_at"] = int(time.time())
    job = st["jobs"][inv["job"] - 1]
    inv["pay_url"] = solana_pay_url(inv, job)
    if fire: webhook(st, "invoice.sent", {"invoice": inv, "job": job})

def webhook(st, event, data):
    url = st.get("webhook")
    if not url: return
    def go():
        try:
            req = urllib.request.Request(url, data=json.dumps({"event": event, "app": "SitePay", "time": int(time.time()), **data}).encode(), headers={"content-type": "application/json", "X-SitePay-Token": st.get("webhook_token", "")})
            urllib.request.urlopen(req, timeout=10).read()
        except Exception as e:
            print("webhook error", e, flush=True)
    threading.Thread(target=go, daemon=True).start()

def poll_invoices():
    while True:
        time.sleep(15)
        try:
            for inv in [i for i in STATE["invoices"] if i["status"] == "sent"]:
                sigs = rpc("getSignaturesForAddress", [inv["reference"], {"limit": 1, "commitment": "confirmed"}])
                if sigs and not sigs[0].get("err"):
                    with lock:
                        inv["status"] = "paid"; inv["sig"] = sigs[0]["signature"]; inv["paid_at"] = int(time.time())
                        webhook(STATE, "invoice.paid", {"invoice": inv, "job": STATE["jobs"][inv["job"] - 1]})
                        save(STATE)
        except Exception as e:
            print("poll error", e, flush=True)

def receipt_svg(r):
    import base64
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="240" height="320"><rect width="240" height="320" fill="#fffdf6" stroke="#ccc"/><text x="120" y="40" font-family="monospace" font-size="18" text-anchor="middle" font-weight="bold">{r["vendor"].upper().replace("&","&amp;")}</text><text x="120" y="62" font-family="monospace" font-size="11" text-anchor="middle">VAT REG 284 1937 22</text><text x="20" y="110" font-family="monospace" font-size="12">{r["date"]}</text><text x="20" y="140" font-family="monospace" font-size="12">{r["item"].replace("&","&amp;")}</text><text x="220" y="140" font-family="monospace" font-size="12" text-anchor="end">{r["amount"]:.2f}</text><line x1="20" y1="170" x2="220" y2="170" stroke="#999" stroke-dasharray="4"/><text x="20" y="195" font-family="monospace" font-size="14" font-weight="bold">TOTAL GBP</text><text x="220" y="195" font-family="monospace" font-size="14" text-anchor="end" font-weight="bold">{r["amount"]:.2f}</text><text x="120" y="260" font-family="monospace" font-size="11" text-anchor="middle">CARD ****4821  THANK YOU</text></svg>'''
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()

def dist_m(a, b):
    R = 6371000
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2-la1)/2)**2 + math.cos(la1)*math.cos(la2)*math.sin((lo2-lo1)/2)**2
    return 2*R*math.asin(math.sqrt(h))

def value(st, r):
    if r["type"] == "hours":
        return round(r["hours"] * st["workers"][r["worker"]]["rate"], 2)
    return round(r["amount"], 2)

def check(st, r):
    flags = []
    site = SITES.get(r["site"])
    if site and r.get("lat") is not None:
        d = dist_m(site, (r["lat"], r["lng"]))
        r["dist_m"] = round(d)
        if d > 500:
            flags.append(f"Wrong location: {d/1000:.1f} km from site")
    if r["type"] == "hours":
        day = sum(x["hours"] for x in st["records"] if x is not r and x["type"] == "hours" and x["worker"] == r["worker"] and x["date"] == r["date"]) + r["hours"]
        if day > 14:
            flags.append(f"Impossible hours: {day:g}h logged on {r['date']}")
    else:
        for x in st["records"]:
            if x is not r and x["type"] == "receipt" and x["vendor"].lower() == r["vendor"].lower() and abs(x["amount"] - r["amount"]) < 0.01 and x["date"] == r["date"]:
                flags.append(f"Duplicate of receipt #{x['id']}")
                break
        prev = [x["amount"] for x in st["records"] if x is not r and x["type"] == "receipt"]
        avg = sum(prev)/len(prev) if prev else 0
        if avg and r["amount"] > 3*avg and r["amount"] > 100:
            flags.append(f"Out-of-pattern spend: £{r['amount']:.0f} vs £{avg:.0f} average")
        if not r.get("photo"):
            flags.append("Missing proof: no receipt photo")
    spent = sum(value(st, x) for x in st["records"] if x is not r and x["site"] == r["site"] and x["status"] != "rejected")
    b = BUDGET.get(r["site"])
    if b and spent + value(st, r) > b:
        flags.append(f"Budget breach: £{spent + value(st, r):.0f} of £{b} site budget")
    return flags

def add_record(st, r):
    st["seq"] += 1
    r["id"] = st["seq"]
    r["created"] = int(time.time())
    r["status"] = "pending"
    r["flags"] = check(st, r)
    r["value"] = value(st, r)
    r["hash"] = hashlib.sha256(json.dumps({k: r[k] for k in ("id","worker","type","date","site","lat","lng") if k in r} | {"value": r["value"]}, sort_keys=True).encode()).hexdigest()
    r["status"] = "needs_approval" if r["flags"] else "ready"
    st["records"].append(r)
    return r

def rpc(method, params):
    req = urllib.request.Request(RPC, data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(), headers={"content-type": "application/json"})
    out = json.load(urllib.request.urlopen(req, timeout=20))
    if "error" in out:
        raise Exception(out["error"].get("message", str(out["error"])))
    return out["result"]

def balance():
    try:
        return rpc("getBalance", [str(TREASURY.pubkey()), {"commitment": "confirmed"}])["value"]
    except Exception:
        return None

def payout(st, r):
    w = st["workers"][r["worker"]]
    lamports = int(r["value"] * LAMPORTS_PER_GBP)
    memo = f"SitePay #{r['id']} {r['type']} £{r['value']:.2f} proof:{r['hash'][:32]}" + (f" approved:{'; '.join(r['flags'])}"[:200] if r["flags"] else "")
    ixs = [transfer(TransferParams(from_pubkey=TREASURY.pubkey(), to_pubkey=Pubkey.from_string(w["wallet"]), lamports=lamports)),
           Instruction(MEMO, memo.encode(), [AccountMeta(TREASURY.pubkey(), True, False)])]
    bh = Hash.from_string(rpc("getLatestBlockhash", [{"commitment": "confirmed"}])["value"]["blockhash"])
    tx = Transaction.new_signed_with_payer(ixs, TREASURY.pubkey(), [TREASURY], bh)
    import base64
    sig = rpc("sendTransaction", [base64.b64encode(bytes(tx)).decode(), {"encoding": "base64"}])
    r["status"] = "paid"
    r["sig"] = sig
    webhook(st, "payout.sent", {"record": {k: v for k, v in r.items() if k != "photo_data"}, "worker": w, "explorer": f"https://explorer.solana.com/tx/{sig}?cluster=devnet"})
    r["lamports"] = lamports
    r["paid_at"] = int(time.time())

def try_pay(st, r):
    try:
        payout(st, r)
    except Exception as e:
        r["pay_error"] = str(e)[:200]

def load():
    if os.path.exists(STATEF):
        return json.load(open(STATEF))
    st = seed(); save(st); return st

def save(st):
    json.dump(st, open(STATEF, "w"))

STATE = load()
for k, v in (("jobs", []), ("invoices", []), ("webhook", os.environ.get("N8N_WEBHOOK_URL", ""))):
    STATE.setdefault(k, v)
if not STATE["jobs"]: create_job(STATE, {"client": "Hannah Patel", "client_email": "hannah@example.com", "title": "Kitchen extension, 14 Elm Road", "site": list(SITES)[0], "total": 24000}, fire=False)

class H(BaseHTTPRequestHandler):
    def _json(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("content-type", "application/json"); self.send_header("content-length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if self.path.startswith("/api/state"):
            return self._json({**{k: v for k, v in STATE.items() if k != "webhook_token"}, "has_token": bool(STATE.get("webhook_token")), "treasury": str(TREASURY.pubkey()), "balance": balance(), "sites": list(SITES), "site_coords": SITES, "budget": BUDGET, "rpc": RPC, "lamports_per_gbp": LAMPORTS_PER_GBP, "stages": STAGES})
        p = "index.html" if self.path in ("/", "") or self.path.startswith("/?") else self.path.lstrip("/").split("?")[0]
        f = os.path.join(DIR, "static", os.path.basename(p))
        if not os.path.exists(f):
            self.send_response(404); self.end_headers(); return
        ct = {"html": "text/html; charset=utf-8", "png": "image/png", "json": "application/json", "svg": "image/svg+xml"}.get(f.rsplit(".", 1)[-1], "application/octet-stream")
        b = open(f, "rb").read()
        self.send_response(200); self.send_header("content-type", ct); self.send_header("content-length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_POST(self):
        global STATE
        body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
        with lock:
            if self.path == "/api/submit":
                r = {k: body.get(k) for k in ("worker","type","date","hours","amount","vendor","item","site","lat","lng","photo","photo_data","note")}
                r["worker"] = int(r["worker"]); 
                if r["type"] == "hours": r["hours"] = float(r["hours"] or 0)
                else: r["amount"] = float(r["amount"] or 0); r["vendor"] = r["vendor"] or "Unknown"
                r = add_record(STATE, r)
                if r["status"] == "ready": try_pay(STATE, r)
                else: webhook(STATE, "record.flagged", {"record": {k: v for k, v in r.items() if k != "photo_data"}, "worker": STATE["workers"][r["worker"]]})
            elif self.path == "/api/approve":
                r = next(x for x in STATE["records"] if x["id"] == int(body["id"]))
                if r["status"] in ("needs_approval", "ready"):
                    r["approved_by"] = "Site manager"; r.pop("pay_error", None); try_pay(STATE, r)
            elif self.path == "/api/reject":
                r = next(x for x in STATE["records"] if x["id"] == int(body["id"]))
                if r["status"] == "needs_approval": r["status"] = "rejected"
            elif self.path == "/api/pay_ready":
                for r in STATE["records"]:
                    if r["status"] == "ready": r.pop("pay_error", None); try_pay(STATE, r)
            elif self.path == "/api/job":
                create_job(STATE, body)
            elif self.path == "/api/invoice_send":
                send_invoice(STATE, next(i for i in STATE["invoices"] if i["id"] == body["id"]))
            elif self.path == "/api/webhook":
                STATE["webhook"] = (body.get("url") or "").strip()
                STATE["webhook_token"] = (body.get("token") or "").strip()
                webhook(STATE, "test", {"message": "SitePay webhook connected"})
            elif self.path == "/api/reset":
                STATE = seed()
            save(STATE)
        return self._json({"ok": True})
    def log_message(self, *a): pass

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    threading.Thread(target=poll_invoices, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()
