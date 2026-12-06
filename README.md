# UPHARZ – Agentic AI Commerce Platform

A Flask + SQLite e-commerce prototype for UPHARZ handmade gifting, with a multi-agent operations layer, real Python tool execution, admin action logs and a recurring inventory watcher.

## Run locally (Windows)
1. Install Python 3.10+.
2. Extract the ZIP and open the `upharz_ai_commerce` folder in VS Code.
3. In terminal:
   ```bash
   python -m venv .venv
   .venv\\Scripts\\activate
   pip install -r requirements.txt
   copy .env.example .env
   python app.py
   ```
4. Open `http://127.0.0.1:5000`.
5. Optional but recommended for LLM-based agentic tool selection: add your own `OPENAI_API_KEY` to `.env`. Never share the key or commit `.env` to GitHub.

macOS/Linux activation: `source .venv/bin/activate`; copy env file with `cp .env.example .env`.

## Pages
- Storefront `/`
- Agent workspace `/agent`
- Admin and agent execution log `/admin`
- Order tracking `/track`

## What is genuinely automated?
1. **Order Agent (event-triggered):** checkout calls Python tools to verify inventory, create an order and order ID, save order items, decrement stock, generate an in-app confirmation and trigger a low-stock scan. The database transaction is the source of truth.
2. **Inventory Agent (scheduled):** APScheduler runs a recurring stock scan (default every 6 hours; configure `INVENTORY_SCAN_HOURS`). It creates an in-app admin alert for items at/below threshold.
3. **Customer Support Agent:** retrieves real order status and line items by order ID.
4. **Sales Agent:** queries live order tables for revenue, order count, best seller and last-24-hour orders.
5. **Catalog Agent:** searches the current product catalogue and stock.
6. **Restock workflow:** creates an admin restock task/notification; it does NOT place supplier purchases.
7. **Agent Activity Log:** records tool calls, agent name, outcome and timestamps for demonstration.

## LLM-based agentic tool calling
When `OPENAI_API_KEY` is configured, the agent uses an LLM to decide which declared tools to call. The LLM can select one or more tools; the Flask backend executes them against the real SQLite database and returns the results to the model. The agent then explains what it did. This is genuine function/tool calling, not just a chatbot response.

Without an API key, the app still demonstrates real database-backed automation through a deterministic offline tool orchestrator. The UI/API reports the mode so the demo does not misrepresent the fallback as LLM reasoning.

## Suggested live demo
1. Place a test order from the storefront.
2. Open Admin and show order creation, inventory deduction, notification and Order Agent logs.
3. Ask the Agent: `Check inventory and create a restock alert if needed`.
4. Ask: `Show today's sales report`.
5. Ask: `Where is order UPH-... ?` using the generated order ID.
6. Explain the recurring scheduled inventory scan and show Scheduler Agent logs after its next run (or trigger `/admin` stock scan for an immediate demonstration).

## Important limitations – do not claim these are connected
- The Instagram page could not be reliably scraped in this environment. Product entries currently in the database are starter catalogue examples and must be replaced with your verified photos, names, prices and stock before publishing.
- No live payment gateway, courier/shipping API, WhatsApp/SMS provider or outbound email service is connected. Customer notifications are currently in-app database notifications.
- The demo does not make supplier purchases or issue refunds. Restock is a task/alert for a human admin.
- This is a learning prototype. Before public production use, add admin authentication/authorization, CSRF protection, input validation, HTTPS, rate limiting, database backups, secure secrets and payment-provider verification. Do not use real customer data until those controls are added.
- For production hosting with multiple web workers, run the scheduler as a separate worker to avoid duplicate scheduled jobs.


## UPHARZ owner dashboard access

The owner dashboard is no longer linked from the public storefront. Visit `/owner-login` to sign in.
Before deploying, add these environment variables in Render:

- `ADMIN_USERNAME`: your private owner username
- `ADMIN_PASSWORD`: a strong, unique owner password
- `SECRET_KEY`: a long, random secret used to sign Flask sessions (do not use the development fallback in production)

All existing `/admin` dashboard and management routes require an authenticated owner session. The existing inventory, order, notification and agent dashboard operations are retained.


## Storefront highlights
The home page has five clickable collection highlights: Bouquets, Keychains, Pots, Cartoons and Accessories. Product cards are filtered by the category stored in SQLite. Existing bouquet, keychain and accessory records are migrated to the matching categories on startup. Pots and Cartoons remain ready as collections; add actual products to those categories when their product names, prices and stock are finalized.

## Scheduler Agent
The Scheduler Agent starts with the Flask app when APScheduler is installed and `DISABLE_SCHEDULER=0`. It triggers the inventory low-stock scan every `INVENTORY_SCAN_HOURS` hours (default: 6), creates owner notifications, and records its activity in the admin log. The owner dashboard shows scheduler status. Set `DISABLE_SCHEDULER=1` to turn it off.

The AI Orchestrator coordinates the six specialized backend workflows: Order, Inventory, Customer Support, Sales, Catalog and Scheduler. These are backend functions/workflows, not six independently running AI models. The LLM selects supported tools when `OPENAI_API_KEY` is configured; otherwise the app uses its clearly identified local fallback.
