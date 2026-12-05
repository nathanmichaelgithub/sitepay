# SitePay

**Verify, pay and prove construction spend in one step, on Solana.**

SitePay is a small web app for building contractors. Workers log hours or snap receipts on their phone, every record is checked automatically, clean records pay out to the worker's Solana wallet straight away, and anything suspicious goes to the site manager to approve or reject. Every payout carries a SHA-256 proof hash in an on-chain memo, so anyone can check it on the explorer and nobody can change it afterwards.

> Runs on **Solana devnet** with a demo exchange rate of £1 = 0.00001 SOL. It is not meant for real money.

## How it works

1. **Worker:** logs hours or uploads a receipt photo. GPS is captured when the record is submitted.
2. **Auto-check:** each record is tested for:
   - duplicate receipts (same vendor, amount and date)
   - wrong location (more than 500 m from the site geofence)
   - impossible hours (more than 14 h in a day)
   - out-of-pattern spend (more than 3× the average receipt)
   - missing proof (no photo, which matters for CIS deductions)
   - site budget breaches
3. **Manager:** sees only the flagged items, each with a map, the photo and the reason it was flagged, then approves or rejects.
4. **Solana:** approved and clean records pay the worker's wallet. The memo carries the record hash and, for flagged items, the manager's approval.

### Client invoicing
Each job is invoiced in three stages, following the usual UK building-contract pattern: **20% deposit, 50% progress payment, 30% on practical completion**. Clients pay each invoice with a **Solana Pay** QR code or link. The server watches the invoice's reference key on-chain and marks the invoice paid when the transfer lands.

### n8n automations
Every event (`invoice.sent`, `invoice.paid`, `record.flagged`, `payout.sent`) is posted to an n8n webhook and authenticated with an `X-SitePay-Token` header. Import `static/n8n-sitepay-workflow.json` into n8n to get:
- invoice emails to clients
- alerts to the manager for flagged records
- payment receipts with an explorer link
- payout logs sent to payroll

## Run it

```bash
pip install -r requirements.txt
python server.py            # http://localhost:8080
```

On first run the server creates a treasury keypair in `~/sitepay-data/treasury.json` and seeds the app with demo workers, records and a job. To fund the treasury, copy its address from the top of the app and request devnet SOL at [faucet.solana.com](https://faucet.solana.com/).

| Env var | Default | Purpose |
|---|---|---|
| `PORT` | `8080` | HTTP port |
| `SOLANA_RPC` | `https://api.devnet.solana.com` | RPC endpoint |
| `SITEPAY_DATA` | `~/sitepay-data` | Treasury key and app state |
| `N8N_WEBHOOK_URL` | – | Initial webhook URL (can also be set in the app) |

**Never commit the treasury key.** `.treasury.json` is listed in `.gitignore`.

## Stack
Python standard-library HTTP server · [solders](https://github.com/kevinheavey/solders) for transactions · Solana System and Memo programs · Solana Pay · Leaflet maps · n8n · a single-file HTML front end that installs as a PWA
