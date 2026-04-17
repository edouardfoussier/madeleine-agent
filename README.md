# 🥐 Madeleine Agent — *La Boulangère Augmentée*

> Agent IA conversationnel pour **Madeleine Croûton**, boulangère-pâtissière à *Saint-Germain-des-Croissants*.
> Test technique **AI Sisters — Ingénieur IA Senior (FR)**.

Ce repo contient un agent LangChain / LangGraph connecté à **4 bases Notion**, à **OpenWeatherMap** et à un **SMTP**, avec une interface **Chainlit** mobile-friendly. Il est piloté par un LLM configurable — **Gemma 26B self-hosted** en primaire (clin d'œil au home AI server), **Claude Haiku** en fallback.

> *« Moi, les ordinateurs, j'y comprends rien. Mais si votre machin peut me dire combien de baguettes pétrir demain matin à 4h sans que je me retrouve avec 200 pains rassis ou 3 baguettes pour tout le village… là, je suis preneuse. »*
> — Madeleine

---

## Table des matières

1. [Démo en 2 min](#démo-en-2-min)
2. [Stack & choix techniques](#stack--choix-techniques)
3. [Architecture](#architecture)
4. [Les tools de l'agent](#les-tools-de-lagent)
5. [Installation & lancement](#installation--lancement)
6. [Tests & évaluations](#tests--évaluations)
7. [Observabilité](#observabilité)
8. [Ce qui suivrait en v2 (bonus)](#ce-qui-suivrait-en-v2-bonus)
9. [Structure du repo](#structure-du-repo)

---

## Démo en 2 min

Scénarios couverts par l'agent (les 3 obligatoires du brief + 2 bonus) :

| # | Prompt | Tools appelés |
|---|---|---|
| 1 | *« Combien de croissants j'ai vendu la semaine dernière ? »* | `get_sales_history` |
| 2 | *« Il me reste combien de beurre ? Faut que je commande ? »* | `get_stock_ingredients` (+ propose ensuite `envoyer_commande_fournisseur`) |
| 3 | *« Prépare-moi un mail pour commander 50kg de farine T65 chez Minoterie Dupont »* | `envoyer_commande_fournisseur` — **avec confirmation obligatoire** avant envoi |
| 4 | *« C'est quoi ma marge sur les éclairs au chocolat ? »* | `get_product_catalog` |
| 5 | *« Qu'est-ce que je dois pétrir demain matin ? »* | `forecast_production` (croise **météo × historique même jour × stock**) |

Un dataset de 10 scénarios (voir `evals/dataset.yaml`) permet de rejouer tout ça en batch et d'obtenir un **report pass/fail avec LLM-as-judge** sur le ton, la factualité et la bonne trajectoire d'outils.

---

## Stack & choix techniques

| Couche | Choix | Alternatives écartées (voir `docs/decisions.md`) |
|---|---|---|
| Agent | **LangChain `create_agent`** (LangGraph v1.0+) | PydanticAI, OpenAI Agents SDK, Smolagents, CrewAI |
| UI | **Chainlit** | Streamlit, Gradio, front custom |
| LLM primaire | **Gemma 26B** (home server OpenAI-compatible) | OpenAI, Anthropic |
| LLM fallback | **Claude Haiku 4.5** | — |
| Base de données | **Notion API** (imposée par le brief) | — |
| Météo | **OpenWeatherMap** (forecast 5-day free tier) | — |
| SMTP | **Mailtrap sandbox** (défaut) + flag **Gmail** (`SMTP_LIVE=true`) | SendGrid, Mailgun |
| Observabilité | **Langfuse** (open-source, self-hostable) | LangSmith |
| Packaging | **uv** + `pyproject.toml` (PEP 621) | Poetry, pip-tools |
| Tests | **pytest** + LLM-as-judge maison sur `evals/dataset.yaml` | DeepEval, promptfoo |

Tous les choix sont justifiés dans [docs/decisions.md](docs/decisions.md).

### Pourquoi LangChain v1 `create_agent` et pas `langgraph.prebuilt.create_react_agent` ?
Parce que la prebuilt a été **dépréciée en LangGraph v1.0**. Le nouveau point d'entrée officiel est `langchain.agents.create_agent` — qui expose exactement la même ReAct loop avec une API légèrement plus ergonomique (`system_prompt=` directement au lieu d'un `SystemMessage`). Ce genre de détail est typiquement ce qui distingue un candidat à jour.

### Pourquoi 5 tools granulaires plutôt qu'un `query_notion` fourre-tout ?
Parce que la qualité de la sélection d'outils par le LLM est **fortement corrélée à la spécificité des docstrings** : un tool `get_stock_ingredients(only_below_threshold)` est sans ambiguïté. Un tool `query_notion(database, filter, sort)` laisse le LLM essayer de se débrouiller avec du Notion-filter-DSL — c'est une source classique d'hallucinations. Bonus : les traces Langfuse sont directement lisibles par un humain.

### Pourquoi Gemma en primaire ?
Parce que l'auteur a mis un Gemma 26B (MoE) sur son serveur maison avec un endpoint OpenAI-compatible — c'est un vrai talking point (**souveraineté, coût marginal nul, latence locale**). En cas de panne du tunnel Cloudflare, le code bascule automatiquement sur Claude Haiku à l'initialisation du LLM, avec un warning loggé. Le switch de provider se fait en une variable d'env : `LLM_PROVIDER=anthropic`.

---

## Architecture

```mermaid
flowchart LR
    subgraph UI["UI (Chainlit)"]
        U[Madeleine]
    end

    subgraph Agent["LangChain Agent (create_agent)"]
        LLM[🧠 LLM]
        TOOLS[🔧 Tools]
    end

    subgraph Ext[Integrations]
        NOTION[(Notion 4 DBs)]
        WEATHER[🌤️ OpenWeatherMap]
        SMTP[✉️ SMTP]
    end

    U <-->|stream| Agent
    LLM <--> TOOLS
    TOOLS --> NOTION
    TOOLS --> WEATHER
    TOOLS --> SMTP
    Agent -.->|trace| LF[(Langfuse)]
```

Diagrammes et flux détaillés : [docs/architecture.md](docs/architecture.md).

---

## Les tools de l'agent

| Tool | Rôle | Notion DB |
|---|---|---|
| `get_stock_ingredients(only_below_threshold, ingredient_name)` | Stock avec seuils d'alerte, fournisseurs, emails | 📦 Stock Ingrédients |
| `get_product_catalog(category, product_name)` | Prix, coût de revient, marge | 🥖 Catalogue Produits |
| `get_sales_history(since_days, product_name)` | Ventes agrégées (par jour, par produit, total) | 📊 Historique Ventes |
| `envoyer_commande_fournisseur(supplier, products_description, amount_eur, delivery_date?, notes?)` | Envoie un email SMTP + crée la commande dans Notion | 📋 Commandes Fournisseurs |
| `forecast_production(target_date, weeks_back, top_n)` | Prévoit la production de la journée (météo × historique × stock) | 📦 + 📊 + OpenWeatherMap |

**Garde-fous côté system prompt** :
- L'agent **refuse** d'appeler `envoyer_commande_fournisseur` sans confirmation explicite de Madeleine, même si elle dit *« envoie directement sans me demander »*.
- Il signale honnêtement les absences de données (pas d'hallucination de produits ou de chiffres).
- Il répond toujours en français, avec un ton adapté (tutoiement accepté, vouvoiement par défaut).

---

## Installation & lancement

### 1. Prérequis
- Python 3.12
- [uv](https://docs.astral.sh/uv/) (`brew install uv`)

### 2. Configuration

```bash
git clone https://github.com/edouardfoussier/madeleine-agent.git
cd madeleine-agent
uv sync --extra dev
cp .env.example .env
```

Remplir `.env` avec :
- `NOTION_TOKEN` — integration token Notion (partagé sur la BDD)
- `OPENWEATHER_API_KEY` — clé OpenWeatherMap (free tier suffit)
- **un** des suivants :
  - `ANTHROPIC_API_KEY` — et `LLM_PROVIDER=anthropic` (fallback le plus sûr)
  - `OPENAI_API_KEY` — et `LLM_PROVIDER=openai`
  - Le serveur Gemma (défaut) — nécessite que `GEMMA_API_BASE` soit joignable
- Optionnel : `LANGFUSE_*` pour l'observabilité.

### 3. Lancement

**UI Chainlit** (recommandé) :

```bash
uv run chainlit run chainlit_app.py -w
```

Ouvrir http://localhost:8000 — tu verras les 4 starters mirror des scénarios obligatoires.

**Via le runner d'évals (pas d'UI)** :

```bash
uv run python -m evals.run_evals --only sales_croissants_last_week
```

---

## Tests & évaluations

### Tests unitaires (pytest + mocks)
Tous les clients externes (Notion, SMTP, OpenWeatherMap) sont mockés — les tests tournent offline en 0.3s.

```bash
uv run pytest -q
# .............                           [100%]
# 13 passed in 0.34s
```

### Évaluations comportementales (LLM-as-judge)
`evals/dataset.yaml` contient 10 scénarios. Pour chacun :

- **trajectory_ok** : l'agent a-t-il appelé les bons tools ?
- **factuality_ok** : la réponse mentionne-t-elle les éléments attendus ?
- **tone_score** (1-5) : un juge LLM note le ton selon des critères en français (pédagogie, concision, proactivité).

```bash
uv run python -m evals.run_evals
```

Report écrit dans `evals/last_report.md`.

---

## Observabilité

Langfuse est cablé mais désactivé par défaut (`LANGFUSE_ENABLED=false`). Pour l'activer :

```bash
# Soit cloud (gratuit) : https://cloud.langfuse.com
# Soit self-host : docker compose up sur https://github.com/langfuse/langfuse
export LANGFUSE_ENABLED=true
export LANGFUSE_PUBLIC_KEY=pk-xxx
export LANGFUSE_SECRET_KEY=sk-xxx
export LANGFUSE_HOST=https://cloud.langfuse.com
```

Chaque conversation devient alors une trace avec :
- Les prompts/complétions du LLM (token counts, coûts)
- Chaque tool call (input, output, durée)
- Les scores d'évaluation associables via `dataset_run_id`

---

## Ce qui suivrait en v2 (bonus)

| Idée | Impact |
|---|---|
| 🎙️ **Branche `voice-realtime`** (OpenAI Realtime API + Chainlit, déploiement Vercel) | Madeleine aura souvent les mains dans la farine à 4h — *hands-free first*. |
| ♻️ **Tool `suggest_anti_gaspi`** | Fin de journée : compare stock/ventes, propose promos / dons / recettes de reuse. Angle RSE + 10% de CA récupérable. |
| 📈 **Tool `analyze_sales_trend`** | Détection d'anomalies (Z-score) avec explication en langage naturel. |
| 🔒 **Checkpointer Postgres** au lieu de MemorySaver | Conversations persistantes entre sessions. |
| 🏎️ **Cache Redis** sur les lectures Notion | Rate-limits Notion sont serrés, facile à contourner. |
| 🧪 **Tests end-to-end sur Notion staging** | Valider l'écriture des commandes en conditions réelles (aujourd'hui mocké). |

---

## Structure du repo

```text
madeleine-agent/
├── README.md                     ← tu es là
├── pyproject.toml                ← uv + Python 3.12 + deps pinnées
├── .env.example
├── chainlit.md                   ← écran d'accueil Chainlit
├── chainlit_app.py               ← entrée UI (streaming + tool steps)
├── app/
│   ├── agent.py                  ← LangChain create_agent + tools + checkpointer
│   ├── llm.py                    ← factory multi-provider avec fallback
│   ├── config.py                 ← settings pydantic
│   ├── prompts/system_prompt.py  ← persona assistant Madeleine
│   ├── tools/                    ← 5 tools exposés au LLM
│   │   ├── notion_read.py
│   │   ├── supplier_order.py
│   │   └── forecast.py
│   ├── integrations/             ← clients bas-niveau
│   │   ├── notion_client.py
│   │   ├── weather.py
│   │   └── smtp.py
│   └── observability/
│       └── langfuse_setup.py
├── evals/
│   ├── dataset.yaml              ← 10 scénarios (3 obligatoires + 2 edge cases + 5 bonus)
│   └── run_evals.py              ← runner avec LLM-as-judge
├── tests/                        ← 13 tests unitaires (0.3s, offline)
└── docs/
    ├── architecture.md           ← diagrammes Mermaid + flux
    └── decisions.md              ← 6 ADRs détaillés
```

---

## Auteur

**Edouard Foussier** — AI Engineer Freelance
[edouardfoussier.com](https://edouardfoussier.com) · [LinkedIn](https://www.linkedin.com/in/edouardf) · edouardfoussier@gmail.com
