# UPHARZ AI Commerce Agent – Demo Script

## 1. Show the storefront
Open `/` and add a product to the cart. Complete the demo checkout with test details only.

## 2. Explain the automation triggered by checkout
The checkout endpoint invokes `tool_create_order()`:
1. `tool_check_inventory()` checks every requested product and quantity against SQLite.
2. If any item is unavailable, order creation is blocked and the customer receives an error.
3. If stock is available, the system creates a unique UPH order ID and stores the order and its line items.
4. Inventory quantities are reduced in the same order-processing workflow.
5. The Notification Agent creates an in-app order confirmation.
6. The Inventory Agent runs a low-stock scan and creates alerts if stock is at/below the threshold.

Show the order confirmation page, then open `/admin` and point to inventory, notifications and Agent Activity Log.

## 3. Demonstrate the agent chat
Open `/agent` and try:
- `Show sales report` – Sales Agent queries the order tables and calculates order count, revenue, last-24-hour orders and best seller.
- `Check low stock` – Inventory Agent reads live stock and creates alerts.
- `Show products and prices` – Shopping Assistant reads the product catalogue.
- `Where is order UPH-...` – Customer Support Agent fetches the order and current status from the database.

## 4. What to say if asked “where is the agent?”
“The agent is the Python orchestration layer in `run_agent()` and the tool functions below it. It interprets the request, chooses the relevant backend tool, executes that tool against the live database, and records the execution in `agent_logs`. Checkout also triggers an autonomous multi-step order workflow without asking the admin to manually check stock or deduct inventory.”

## 5. Scope and honest limitations
This version is a functional local prototype with deterministic tool selection. It is not yet an LLM reasoning agent. No real payment gateway, courier API, email/SMS provider or production admin authentication is connected. The in-app notifications are real database records, not external messages. For a production deployment, add those integrations and security controls before using real customers or payments.
