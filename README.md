# Twiggy Genie

Twiggy Genie is a food ordering assistant in development. The goal is to help diners find food that fits their diet, allergies, budget and delivery window. Diners review the cart before placing a simulated order.

**Current development happens on [dev](https://github.com/balajiraparti/twiggy-genie/tree/dev).** The main branch holds the starting point until the project is ready for release.

## Local setup

Use Git and Python 3.11. The current checker uses only the Python standard library.

```sh
git clone --branch dev https://github.com/balajiraparti/twiggy-genie.git
cd twiggy-genie
```

Download the [original assessment dataset](https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip). Extract it so that the files appear in this folder relative to the repository root. The downloaded files stay local.

```text
1797832421911-twiggy_genie_v1/
  twiggy_genie_v1/
    dishes.csv
    dishes.json
    intents.json
    restaurants.csv
    restaurants.json
    README.md
```

Run these commands from the repository root on dev.

```sh
python backend/check_dataset.py
python -B -m unittest discover -s backend/tests -v
```

Expect 120 restaurants, 3,000 dishes and 40 intent IDs. The checker verifies that each menu contains 25 dishes and that the CSV files match the JSON. To check a different location, pass the folder containing the JSON files to the first command. The tests use the folder shown above.

## Reproduce the dataset analysis

Use the same local extract. In PowerShell, run the following from the repository root. These optional dependencies are separate from the checker.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-analysis.txt
.\.venv\Scripts\python.exe -m ipykernel install --sys-prefix --name twiggy-audit --display-name "Twiggy audit"
.\.venv\Scripts\python.exe -m jupyterlab DATASET_ANALYSIS.ipynb
```

Select **Twiggy audit** and **Restart Kernel and Run All Cells** in the [notebook](DATASET_ANALYSIS.ipynb). Compare the final ledger with the [report](DATASET_ANALYSIS.md). The verified v1 run passed 105/105 checks. Clear outputs before committing to keep the supplied data local.

## Local screen preview

Follow the [25-frame screen tour](web/SCREENS.md) to exercise account setup, discovery, budget changes, approvals and order tracking.

Use Node 22.12+ and npm with the original extract above. From the repository root run the commands below, then open the URL printed by Vite. Select Sign in and Continue in demo. No credentials are needed. Use fictional information only. Refresh clears the in-memory session. The simulated controls never grant access or send an order.

Try the homepage request, expand a name and add a portion. The local keyword matcher promotes D0452 when eligible to reproduce the Stitch example. Try “Make it two” for the budget prompt, “Nearby restaurants” for menus or “Chinese food, allergic to soy” for a conflict. Activity shows simulated events. Only a subset of phrases is recognized. Do not rely on this preview for food safety. The build includes the local open menu in its bundle. Keep it private.

```sh
cd web
npm ci
npm run dev
```

To check the UI run `npm run build`, then `npx playwright install chromium` and `npm test`. Alternatively set BROWSER_PATH to a local Chromium-based executable. [Browser tests](web/ui.spec.ts) run at desktop and phone widths.

## FastAPI commerce service

Use Python 3.11 and PostgreSQL. Keep the root .env private. Set DATABASE_URL or SUPABASE_CONNECTION_URI to your Postgres connection URI. DATABASE_URL takes priority. For Supabase use the session pooler URI with the database password URL-encoded and sslmode=require. A Supabase API key cannot replace the database URI. Use a separate disposable database for tests.

```powershell
python -m venv backend/.venv
backend/.venv/Scripts/python.exe -m pip install -r backend/requirements.txt
backend/.venv/Scripts/python.exe -m backend.db init
backend/.venv/Scripts/python.exe -m backend.db seed
$env:ENABLE_EVAL_TOKENS = "true"
backend/.venv/Scripts/python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Open [Swagger](http://127.0.0.1:8000/docs). GET /healthz checks the process and GET /readyz checks schema v1 and catalogue counts. Init creates a private twiggy schema once. Seed uses the local extract above and skips existing IDs so changes to availability survive. Keep this schema outside PostgREST. Use a database owner for setup and a trusted server-only account for runtime.

Set TEST_DATABASE_URL in the shell to a **local test server** with permission to create databases and run `backend/.venv/Scripts/python.exe -m pytest backend/tests -q`. Integration tests create and remove a uniquely named temporary database. They skip without this variable.

## Environment

The checker needs no keys. [.env.example](.env.example) lists the database and token settings plus future service settings. Auth0 and LLM keys are unnecessary for commerce testing. Keep credentials out of Git, screenshots and logs.

## Test logins and evaluation

With FastAPI running, request a synthetic user in a second PowerShell window. Test issuance is off by default. Enable it only in a controlled demo environment. Tokens expire after 24 hours. Keep using the same token for that user's cart and history. No passwords, agent or MCP client are involved.

```powershell
$env:TWIGGY_API_URL = "http://127.0.0.1:8000"
$profile = @{ diet = "veg"; allergens = @("peanut"); city = "Bengaluru"; budget = 500 }
$reply = Invoke-RestMethod -Method Post -Uri "$env:TWIGGY_API_URL/api/eval/token" -ContentType "application/json" -Body ($profile | ConvertTo-Json)
$headers = @{ Authorization = "Bearer $($reply.token)" }
```

Use the Authorization header on the REST routes below. Alternatively use Swagger's **Authorize** with just the token. Never publish tokens or confirmation IDs.

```powershell
$api = "$env:TWIGGY_API_URL/api"
Invoke-RestMethod "$api/restaurants?cuisine=Chinese&veg_only=true&max_price=300&min_rating=4&max_eta_minutes=60" -Headers $headers
Invoke-RestMethod "$api/restaurants/R019/menu" -Headers $headers
$cart = Invoke-RestMethod "$api/cart/items" -Method Post -Headers $headers -ContentType application/json -Body '{"dish_id":"D0452","quantity":1,"expected_version":0,"request_id":"add1"}'
$review = Invoke-RestMethod "$api/orders/preview" -Method Post -Headers $headers -ContentType application/json -Body (@{expected_version=$cart.version; request_id="preview1"} | ConvertTo-Json)
$review | Select-Object restaurant_name,lines,total,eta_minutes,destination_summary,expires_at
```

Only after reviewing the terms and deciding to confirm this ₹286 simulated order, run the following. The example uses one stage. Above ₹2,000 show the new challenge and wait for a second approval with the new confirmation ID.

```powershell
$order = Invoke-RestMethod "$api/orders" -Method Post -Headers $headers -ContentType application/json -Body (@{confirmation_id=$review.confirmation_id; request_id="place1"} | ConvertTo-Json)
Invoke-RestMethod "$api/orders/$($order.order_id)" -Headers $headers
```

See the [commerce route guide](docs/COMMERCE.md) for cart edits, approval offers, tracking, cancellation and retries. The React preview is independent. No MCP or agent endpoints run in this service.

## Feature status

| Area | Current status on dev |
|---|---|
| Local dataset checker and notebook | Seven tests passed and 105 analysis checks reproduced |
| UI1 · Homepage, demo profile and consent | Local preview only |
| UI2 · Chat, discovery, Activity and cart | Local preview only |
| UI3 · Order review, approvals, tracking and receipts | Local preview only |
| Postgres schema and seed | Verified locally and imported into Supabase |
| Evaluator profiles, search, carts and simulated orders | FastAPI with Postgres. Verified locally and smoke-tested against Supabase |
| MCP server and Genie chat | Planned |
| Activity API, evaluation runner and deployment | Planned |

Follow [project status on dev](https://github.com/balajiraparti/twiggy-genie/blob/dev/PROJECT_STATUS.md) for feature dependencies, evidence and the next step.

## How it fits together

The checker reads the original files without changing them. It checks IDs first, counts dishes per restaurant, then compares every CSV row with the matching JSON record. It exits with code 1 if a check fails.

Read the [system design](ARCHITECTURE.md) or open [architecture.drawio](architecture.drawio) in diagrams.net. The first five pages cover the planned services, core data model, order approval, design trade-offs and [Genie memory pattern](memory-pattern.md). Page six shows the implemented commerce API. Persistent memory and vector search are planned. The preview clears its session on refresh.

The [API guide](docs/API_DESIGN.md) describes requests and errors. The [database guide](docs/DATABASE_DESIGN.md) explains the tables, indexes and checkout transactions.

## AI usage log

| Date | Assistance | Verification |
|---|---|---|
| 2026-12-22 | ChatGPT and Codex helped inspect the dataset, draft the product and system designs, write the Python checker and tests, and prepare the repository documentation. | Checked the local catalogue and ran seven tests. The proposed services still need implementation and integration tests. |
| 2026-12-23 | Google Stitch and Codex helped design the desktop and mobile ordering flows. | Checked the design inventory and removed per-dish photographs. Suggestions show names first. Live interactions remain untested. |
| 2026-12-23 | Codex built the reproducible catalogue notebook and checked the definition of base dish names. | Executed all 12 code cells and reran the seven dataset tests. Intent counts measure catalogue coverage only. |
| 2026-12-23 | Codex adapted Stitch UI1 · Homepage, demo profile and consent. | Build passed and 2 browser checks passed with demo state. |
| 2026-12-23 | Codex adapted Stitch UI2 · Chat, discovery, Activity and cart. | Build passed and 4 browser checks passed with demo state. |
| 2026-12-23 | Codex adapted Stitch UI3 · Order review, approvals, tracking and receipts. | Build passed and 10 browser checks passed with demo state. |
| 2026-12-23 | Codex designed the agent memory layers and compared pgvector with Chroma. | Checked documentation links, tool names and diagram structure. No runtime integration tested. |
| 2026-12-23 | Codex implemented FastAPI health checks, psycopg setup and transactional import. | Nine tests passed. Checked Supabase counts and local HTTP probes. |
| 2026-12-23 | Codex implemented and tested the bearer-authenticated commerce routes. | 23 tests passed on isolated Postgres. One Supabase simulation was placed, cancelled and retrieved after restarting the API. |

## Development workflow

Work on one feature at a time on dev. Test each change, update the relevant guides and project status, then commit and push it separately. Keep main unchanged until the final release review.
