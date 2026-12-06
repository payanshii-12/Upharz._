# UPHARZ Agentic AI – Architecture and viva notes

## Agents and responsibilities
The AI Orchestrator coordinates the capabilities below. These specialized agents are backend functions/workflows, not necessarily six independently running AI models.
- **Order Agent:** activated by checkout; checks stock, creates order records, decrements inventory and creates confirmation notification.
- **Inventory Agent:** scheduled stock watcher; identifies products at/below threshold and creates restock alerts.
- **Customer Support Agent:** looks up order status and items from SQLite.
- **Sales Agent:** computes business metrics from actual orders and order items.
- **Catalog Agent:** searches the live catalogue.
- **Scheduler Agent:** runs recurring background inventory scans at the configured interval; it creates low-stock notifications and activity-log entries.
- **AI Orchestrator:** when an API key is configured, an LLM selects declared function tools. Python executes each tool; the result is returned to the LLM for a grounded response.

## Example viva answer
**Q: Where is the agent?**
A: The agent orchestration layer is in `app.py`, in `run_agent()`. With `OPENAI_API_KEY`, the LLM selects tools from `AGENT_TOOLS`; `execute_tool()` dispatches those calls to Python functions that read or write the SQLite database. Without a key, a clearly identified offline tool orchestrator is used.

**Q: What is automated?**
A: Checkout triggers order validation and processing, inventory deduction and confirmation notification. The Scheduler Agent triggers the Inventory Agent to scan stock every configured number of hours. Sales and support agents query live database records when requested.

**Q: Is it fully autonomous?**
A: It autonomously executes bounded store workflows and read/report tools. High-impact or external actions such as payments, refunds, supplier purchases and courier bookings are intentionally not enabled; they require integrations and human approval.

## Tool execution evidence
Open `/admin` and inspect Agent Activity Log. It records actions such as `check_inventory`, `create_order`, `low_stock_scan`, `sales_report`, `lookup_order`, `tool_selected` and scheduled scans.
