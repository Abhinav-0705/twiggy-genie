# Architecture — Twiggy Genie

## System Diagram

```mermaid
flowchart LR
    U["User / Browser"] --> G["Genie Web App<br/>(Next.js + Voice + Live Cart)"]
    E["Claude / Cursor / MCP Inspector / Evals"] --> M["Twiggy MCP Server<br/>(/mcp/, Streamable HTTP + Bearer Auth)"]
    G --> A["Genie Agent Loop<br/>(SSE Streaming + HITL Gate)"]
    A --> C["Twiggy Commerce & Guardrail Engine<br/>(Diet, Allergens, Budget, Confirm Hash)"]
    M --> C
    C --> D[("SQLite / PostgreSQL<br/>(ACID Transactions)")]
    C --> S["Order Simulator + SSE"]
    S --> G
```

## Core Data Model
- **`users`**: `id`, `email`, `password_hash`, `city`, `address`, `lat`, `lng`, `diet` (`veg | jain | eggetarian | nonveg`), `allergens` (JSON), `default_budget`, `is_eval_user`.
- **`restaurants`**: `id`, `name`, `city`, `cuisine`, `rating`, `lat`, `lng`, `is_open`, `avg_prep_time_min`, `untrusted_description` (stored for audit only; never returned to LLM).
- **`dishes`**: `id`, `restaurant_id`, `name`, `price`, `diet_type`, `is_jain_friendly`, `spice_level`, `allergens`, `ingredients`, `prep_time_min`, `is_available`.
- **`cart_items`**: per-user, single-restaurant cart items.
- **`confirmation_tokens`**: `id`, `user_id`, `cart_snapshot_hash` (SHA-256), `total_amount`, `requires_high_value_ack`, `used`, `expires_at` (5 min TTL).
- **`orders`**: `id`, `user_id`, `restaurant_id`, `items_snapshot`, `total_amount`, `status`, `eta_minutes`, `delivery_address`.
- **`group_orders` & `group_order_items`**: shareable group code + per-member items checked against each member's own guardrails.

## Key Design Decisions & Trade-offs

### 1. Why `confirmation_id` lives in server code (and not just the prompt)
- `preview_order` creates a single-use, 5-minute expiring token in the database alongside a **SHA-256 hash of the live cart snapshot** (restaurant, dish IDs, quantities, unit prices, total, delivery address).
- `place_order` verifies the token belongs to the user, is unused and unexpired, matches the live cart hash byte-for-byte (blocking TOCTOU cart swaps), and enforces `confirm_high_value=True` above ₹2,000.
- **Genie HITL Gate vs External MCP Clients:** In Genie's web app, `place_order` is excluded from autonomous same-turn LLM tool calls — `preview_order` pauses the turn and renders the **Safety Receipt** with an explicit **Approve & Place Order** button (`POST /api/chat/approve`). External MCP clients (Claude Desktop/Cursor) rely on MCP `ToolAnnotations(destructiveHint=True)` for client-side user confirmation.

### 2. Prompt Injection Defense-in-Depth
- `untrusted_description` is **omitted entirely** from all API and MCP tool responses (`search_restaurants`, `get_menu`), eliminating restaurant-description injections at the root.
- Dish names are sanitized and length-capped (`sanitize_text`), and even if an LLM is manipulated, server-side diet, allergen, closed-store, and confirmation guardrails still block unsafe mutations.

### 3. Fail-Closed Allergen & Diet Enforcement
- Allergens expand through a synonym map (`peanut` ↔ `groundnut`/`moongphali`, `tree_nut` ↔ `cashew`/`kaju`/`almond`/`badam`, `dairy` ↔ `paneer`/`ghee`/`milk`, etc.) and check `allergens`, `ingredients`, and `dish.name`.
- Missing allergen or diet metadata fails closed (blocks the dish rather than guessing safe).

### 4. How Genie Decides to Ask vs Act
- **Act immediately:** unambiguous dish/cuisine/budget requests, read-only searches, and explicit cart edits.
- **Ask ONE clarifying question:** genuinely underspecified requests (e.g., *"order dinner"* with no cuisine, mood, or budget).
- **Always pause before ordering:** `preview_order` always surfaces the Safety Receipt and waits for explicit approval.

