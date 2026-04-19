# 🥐 Madeleine Agent — *The Augmented Baker*

> Conversational AI agent for **Madeleine Croûton**, a French baker-pastry chef in *Saint-Germain-des-Croissants*.
> AI Sisters — Senior AI Engineer technical test (FR).

A LangChain / LangGraph agent wired to **4 Notion databases**, **OpenWeatherMap** and **SMTP**, served through a mobile-friendly **Chainlit** UI in **text + voice**. The LLM is switchable at runtime via a chat-settings dropdown — **Claude Haiku 4.5** (default), **GPT-4.1 mini**, or **Gemma 4 26B MoE (Q4_K_M) self-hosted** (Nvidia DGX Spark, llama.cpp OpenAI-compatible). Voice mode runs on **OpenAI Realtime `gpt-realtime`**.

> *« Moi, les ordinateurs, j'y comprends rien. Mais si votre machin peut me dire combien de baguettes pétrir demain matin à 4h sans que je me retrouve avec 200 pains rassis ou 3 baguettes pour tout le village… là, je suis preneuse. »*
> — Madeleine

<p align="center">
  <img src="docs/demo.gif" alt="Live demo on iPhone (PWA installed, voice + text, real email send, inline chart)" width="320">
</p>

> _Live demo on iPhone — the app installed as a PWA from Safari, voice + text modes, real email send, inline chart._

👉 French version of this README : [README.md](README.md) (canonical, more detailed).

---

## What it does, in 2 minutes

| # | Prompt | Tools called |
|---|---|---|
| 1 | *"How many croissants did I sell last week?"* | `get_sales_history` |
| 2 | *"How much butter do I have left? Should I reorder?"* | `get_stock_ingredients` (+ proposes `envoyer_commande_fournisseur`) |
| 3 | *"Draft an email to order 50kg of T65 flour from Dupont"* | `envoyer_commande_fournisseur` — **explicit confirmation required** before sending |
| 4 | *"What's my margin on chocolate éclairs?"* | `get_product_catalog` |
| 5 | *"What should I bake tomorrow morning?"* | `forecast_production` (weather × same-weekday history × stock) |
| 6 | *"Compare croissant and baguette sales"* | `render_sales_chart` (multi-product lines inline) |
| 7 | *"Rank my products by margin"* | `render_product_ranking_chart` (horizontal bar chart) |

**Voice mode**: one click on the mic icon opens an OpenAI Realtime session — Madeleine speaks, the agent replies in speech, with access to the **same 9 tools** as in text mode. Needs `OPENAI_API_KEY`; text mode keeps working without.

An 11-scenario eval dataset (`evals/dataset.yaml`) replays everything in batch and produces a **pass/fail report with an LLM-as-judge** scoring tone, factuality and tool trajectory — **multi-model side-by-side** (`--models anthropic,gemma,openai`).

---

## Key design choices

| Layer | Choice | Rejected alternatives |
|---|---|---|
| Agent | **LangChain `create_agent`** (LangGraph v1.0+) | PydanticAI, OpenAI Agents SDK, Smolagents, CrewAI |
| UI | **Chainlit** (text + voice, single entry) | Streamlit, Gradio, custom front |
| Default text LLM | **Claude Haiku 4.5** | — |
| Alt LLMs (chat settings) | **GPT-4.1 mini**, **Gemma 4 26B MoE Q4_K_M** (self-hosted DGX Spark) | — |
| LLM fallback | **Claude Haiku 4.5** on Gemma failure | — |
| Voice | **OpenAI Realtime `gpt-realtime`** (PCM16 24 kHz, server VAD, barge-in, 1.2× speed) | ElevenLabs + Whisper separately |
| Database | **Notion API** (mandated by the brief) | — |
| Weather | **OpenWeatherMap** 5-day forecast (free tier) | — |
| SMTP | **Mailtrap sandbox** (default) + **Gmail live** flag + test-redirect to self | SendGrid, Mailgun |
| Observability | **Langfuse** (open-source, self-hostable) | LangSmith |
| Charting | **Plotly** inline via `cl.Plotly` (custom bakery palette) | vega-lite, matplotlib |
| Packaging | **uv** + `pyproject.toml` (PEP 621) | Poetry, pip-tools |
| Testing | **pytest** (26 offline tests) + home-grown LLM-as-judge | DeepEval, promptfoo |

### Why a fine-grained tool surface
LLM tool-picking quality is **strongly correlated with docstring specificity**. A `get_stock_ingredients(only_below_threshold)` is unambiguous; a `query_notion(database, filter, sort)` lets the model hallucinate its way through Notion's filter DSL. Bonus: Langfuse traces read like plain English.

The brief asks for *"at least 3 tools: Notion read, email sending, + 1 of your choice"*. Here the Notion read is split into 3 sub-tools (stock / catalog / sales) = **one tool per Notion database**. Extras (`forecast_production`, the 2 chart tools, `calculate`, `get_notion_page_url`) round things out to **9 tools**.

### Why Gemma as an option
Because I run **Gemma 4 26B MoE (Q4_K_M)** on an Nvidia DGX Spark at home (llama.cpp with an OpenAI-compatible endpoint). That's a real talking point: **sovereignty, near-zero marginal cost, local latency**. Claude Haiku is the default for demo reliability, but the jury can switch to Gemma or GPT-4.1 mini in one click via chat settings. Auto-fallback to Haiku if Gemma is unreachable at startup.

---

## Tools (9 total, shared between text and voice)

### 🗂️ Notion reads (brief-mandatory — one tool per DB)
| Tool | Role | Notion DB |
|---|---|---|
| `get_stock_ingredients(only_below_threshold, ingredient_name)` | Stock with reorder thresholds, suppliers, emails | 📦 Ingredient Stock |
| `get_product_catalog(category, product_name)` | Retail price, cost of goods, margin | 🥖 Product Catalog |
| `get_sales_history(since_days, reference_date, product_name)` | Rolling sales (per-day, per-product) + partial-match + `latest_entries_for_product` fallback when the window is empty | 📊 Sales History |

### ✉️ Real-world write (brief-mandatory)
| Tool | Role | Notion DB |
|---|---|---|
| `envoyer_commande_fournisseur(supplier, products_description, amount_eur, delivery_date?, notes?, email_body?, email_subject?)` | Sends a **multipart HTML + text** SMTP email **after explicit confirmation**, using the exact body Madeleine validated, and logs the order in Notion | 📋 Supplier Orders |

### ➕ Third tool (free choice)
| Tool | Role | Sources |
|---|---|---|
| `forecast_production(target_date, weeks_back, top_n)` | Tomorrow's baking plan, blending **weather × same-weekday sales × current stock**. Falls back to "any matching weekday" when the dataset doesn't cover the last 4 weeks. | 📦 + 📊 + OpenWeatherMap |

### 📈 Inline visualisation (inspired by [nao](https://github.com/getnao/nao))
| Tool | Role |
|---|---|
| `render_sales_chart(products?, since_days, reference_date)` | Single product → daily line. Multi (`['croissant', 'baguette']`) → overlaid lines with legend. None → top-5 bar. Rendered via `cl.Plotly` in the bakery palette. |
| `render_product_ranking_chart(metric, top_n, category)` | Horizontal bar ranking the catalog by `margin_pct` (default), `price_eur` or `cost_eur`, optionally filtered by category. |

### 🧰 Cross-cutting robustness
| Tool | Role |
|---|---|
| `calculate(expression)` | Deterministic calculator (AST parser, no `eval`). Mandatory for 3+ operands — stops the silent float-sum errors every LLM makes. |
| `get_notion_page_url(database)` | Direct links to the 4 Notion DBs so Madeleine can edit what the agent cannot write (stock, catalog, sales). |

**System-prompt guardrails**
- The agent **refuses** `envoyer_commande_fournisseur` without explicit confirmation, even if asked to "just send it".
- Two-turn email protocol: (1) drafts the exact body and shows it; (2) on "yes", sends it **verbatim** via `email_body=` — zero drift between what Madeleine validated and what goes out.
- Honestly surfaces missing data (no made-up products or figures).
- **Always** uses `calculate` for any 3+-operand math.
- Auto-switches language: French by default, English if the user writes in English.

---

## Run it locally

### Prerequisites
- Python 3.12
- [uv](https://docs.astral.sh/uv/) (`brew install uv`)

### Setup

```bash
git clone https://github.com/edouardfoussier/madeleine-agent.git
cd madeleine-agent
uv sync --extra dev
cp .env.example .env
```

Fill `.env`:
- `NOTION_TOKEN` — Notion integration token (shared on all 4 DBs)
- `OPENWEATHER_API_KEY` — free tier is enough
- **At least one** text LLM key: `ANTHROPIC_API_KEY` (recommended) / `OPENAI_API_KEY` / `GEMMA_API_BASE`+`GEMMA_API_KEY`
- Optional but nice:
  - `OPENAI_API_KEY` — enables the voice mode (mic icon)
  - `LANGFUSE_*` — observability, eval scores pushed automatically
  - `SMTP_LIVE=true` + `GMAIL_APP_PASSWORD` + `SMTP_TEST_REDIRECT_TO=you@example.com` — real Gmail sends redirected to your inbox during testing

### Launch

```bash
uv run chainlit run chainlit_app.py -w
```

Open http://localhost:8000. The UI auto-adapts to your browser's language. Click the gear icon to switch text model or voice; click the mic icon to talk.

---

## Tests & evaluations

```bash
# 26 unit tests, all integrations mocked — runs offline in < 1 s
uv run pytest -q

# Single-model eval (.env provider)
uv run python -m evals.run_evals

# Cross-model comparison, side-by-side matrix
uv run python -m evals.run_evals --models anthropic,gemma,openai
```

Each run writes an archive to `evals/reports/YYYY-MM-DD_HH-MM_<models>.md` and updates `evals/last_report.md`. With Langfuse enabled, **5 custom scores** per trace (`trajectory_ok`, `factuality_ok`, `tone`, `passed`, `latency_s`) + a **`user_feedback`** score pushed by the Chainlit 👍 / 👎 buttons — closing the loop between automated judge and live feedback.

### Prompt + dataset synchronised to Langfuse

```bash
uv run python scripts/sync_langfuse.py
```

Pushes the `madeleine-system` and `madeleine-judge` templates to **Prompt Management** (mustache, versioned, `production` label) plus the 11-scenario golden set to **Datasets**. Local files remain the source of truth; Langfuse serves as the UI for prompt iteration, annotation queues, and observation-level LLM-as-a-judge automations ([Langfuse v4](https://langfuse.com/docs/v4)).

---

## Author

**Edouard Foussier** — AI Engineer Freelance
[edouardfoussier.com](https://edouardfoussier.com) · [LinkedIn](https://www.linkedin.com/in/edouardf) · edouardfoussier@gmail.com
