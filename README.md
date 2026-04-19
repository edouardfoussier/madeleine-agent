---
title: Madeleine Agent
emoji: 🥐
colorFrom: yellow
colorTo: red
sdk: docker
app_port: 7860
pinned: true
license: mit
short_description: Conversational AI agent (text + voice) for a French bakery
fullWidth: true
startup_duration_timeout: 10m
header: default
tags:
  - agent
  - langchain
  - langgraph
  - chainlit
  - notion
  - openai-realtime
  - voice
  - rag
  - french
  - bakery
  - ai-sisters
  - test-technique
thumbnail: >-
  https://raw.githubusercontent.com/edouardfoussier/madeleine-agent/main/docs/demo.gif
models:
  - google/gemma-3-27b-it
---

# 🥐 Madeleine Agent — *The Augmented Baker*

> Conversational AI agent for **Madeleine Croûton**, a 55-year-old French baker in *Saint-Germain-des-Croissants*.
> **AI Sisters — Senior AI Engineer technical test**. Built with LangChain / LangGraph + Chainlit + Notion + OpenAI Realtime for voice.

<p align="center">
  <img src="https://raw.githubusercontent.com/edouardfoussier/madeleine-agent/main/docs/demo.gif" alt="Live demo — PWA on iPhone, voice + text, real email send, inline chart" width="320">
</p>

> *« Moi, les ordinateurs, j'y comprends rien. Mais si votre machin peut me dire combien de baguettes pétrir demain matin à 4h sans que je me retrouve avec 200 pains rassis ou 3 baguettes pour tout le village… là, je suis preneuse. »*
> — Madeleine

The agent **auto-switches language** : type French and it replies in French, type English and it replies in English. All starter pills adapt too.

---

## What it does in 2 minutes

| Prompt | Tools called |
|---|---|
| *How many croissants did I sell last week?* | `get_sales_history` |
| *How much butter do I have left? Should I reorder?* | `get_stock_ingredients` → proposes `envoyer_commande_fournisseur` |
| *Draft an email to order 50 kg of T65 flour from Dupont* | `envoyer_commande_fournisseur` — **explicit confirmation required** before sending |
| *What's my margin on chocolate éclairs?* | `get_product_catalog` |
| *What should I bake tomorrow morning?* | `forecast_production` (weather × same-weekday sales × stock) |
| *Compare croissant and baguette sales* | `render_sales_chart` (multi-product lines, inline Plotly) |
| *Rank my products by margin* | `render_product_ranking_chart` (horizontal bar) |

Click the mic icon to go **voice-first** (OpenAI Realtime, `gpt-realtime`) — same 9 tools, spoken replies, barge-in supported.

---

## Stack highlights

- **Agent** : LangChain `create_agent` (LangGraph v1.0+), 9 granular tools shared between text and voice.
- **LLMs** : Claude Haiku 4.5 by default, GPT-4.1 mini as alt — switchable in chat settings.
- **Voice** : OpenAI Realtime `gpt-realtime`, PCM16 24 kHz, server VAD, 4 feminine voices picker.
- **Observability** : Langfuse traces + 5 custom scores per eval run + `user_feedback` from the 👍 / 👎 thumbs.
- **Evaluation** : 11-scenario golden set + LLM-as-judge + multi-model comparison report (markdown + Langfuse dataset).
- **UI** : Chainlit with a custom warm bakery palette, mobile-friendly, PWA-installable.

---

## Source code & documentation

👉 **GitHub (with full French README, 400+ lines of deep-dive) :** [github.com/edouardfoussier/madeleine-agent](https://github.com/edouardfoussier/madeleine-agent)

👉 **English README :** [README.en.md](https://github.com/edouardfoussier/madeleine-agent/blob/main/README.en.md)

---

## Secrets needed to run this Space

Configure these in **Settings → Variables and secrets** :

- `ANTHROPIC_API_KEY` — default text LLM (Claude Haiku 4.5)
- `NOTION_TOKEN` + `NOTION_DB_STOCK` / `_CATALOG` / `_SALES` / `_ORDERS` — 4 bakery databases
- `OPENWEATHER_API_KEY` — forecast for Bormes-les-Mimosas
- `OPENAI_API_KEY` — enables voice mode + GPT-4.1 mini fallback (optional)
- `LANGFUSE_ENABLED=true` + `LANGFUSE_PUBLIC_KEY` + `LANGFUSE_SECRET_KEY` + `LANGFUSE_HOST` — observability (optional)
- `GEMMA_API_BASE` + `GEMMA_API_KEY` + `GEMMA_MODEL` — if the owner routes their self-hosted Gemma 4 via a Cloudflare Tunnel (optional)
- `SMTP_HOST` / `SMTP_PORT` / `SMTP_USER` / `SMTP_PASSWORD` — Mailtrap sandbox is safest for a public demo

---

## License

MIT — see GitHub repo.

## Author

**Édouard Foussier** · AI Engineer Freelance
[edouardfoussier.com](https://edouardfoussier.com) · [LinkedIn](https://www.linkedin.com/in/edouardf) · edouardfoussier@gmail.com
