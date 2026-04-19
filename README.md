# 🥐 Madeleine Agent — *La Boulangère Augmentée*

> Agent IA conversationnel pour **Madeleine Croûton**, boulangère-pâtissière à *Saint-Germain-des-Croissants*.
> Test technique **AI Sisters — Ingénieur IA Senior (FR)**.

Ce repo contient un agent LangChain / LangGraph connecté à **4 bases Notion**, à **OpenWeatherMap** et à un **SMTP**, avec une interface **Chainlit** mobile-friendly. Il est piloté par un LLM configurable via un sélecteur en chat settings — **Claude Haiku 4.5** par défaut, **GPT-4.1 mini**, ou **Gemma 4 26B MoE (Q4_K_M) self-hosted** (clin d'œil au home AI server Nvidia DGX Spark) via un endpoint OpenAI-compatible.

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

Un dataset de 10 scénarios (voir `evals/dataset.yaml`) permet de rejouer tout ça en batch et d'obtenir un **report pass/fail avec LLM-as-judge** sur le ton, la factualité et la bonne trajectoire d'outils — y compris en mode **multi-modèles comparés côte à côte** (`--models anthropic,gemma,openai`).

---

## Stack & choix techniques

| Couche | Choix | Alternatives écartées |
|---|---|---|
| Agent | **LangChain `create_agent`** (LangGraph v1.0+) | PydanticAI, OpenAI Agents SDK, Smolagents, CrewAI |
| UI | **Chainlit** | Streamlit, Gradio, front custom |
| LLM par défaut | **Claude Haiku 4.5** | — |
| LLM alternatifs (chat settings) | **GPT-4.1 mini**, **Gemma 4 26B MoE Q4_K_M** (self-hosted DGX Spark) | OpenAI, Anthropic |
| LLM fallback | **Claude Haiku 4.5** | — |
| Base de données | **Notion API** (imposée par le brief) | — |
| Météo | **OpenWeatherMap** (forecast 5-day free tier) | — |
| SMTP | **Mailtrap sandbox** (défaut) + flag **Gmail** (`SMTP_LIVE=true`) | SendGrid, Mailgun |
| Observabilité | **Langfuse** (open-source, self-hostable) | LangSmith |
| Packaging | **uv** + `pyproject.toml` (PEP 621) | Poetry, pip-tools |
| Tests | **pytest** + LLM-as-judge maison sur `evals/dataset.yaml` | DeepEval, promptfoo |

Chaque choix est justifié dans [docs/architecture.md](docs/architecture.md) (section *Choix de design clés*). Les alternatives principales — LangGraph custom, PydanticAI, Smolagents, Streamlit, Gradio, LangSmith, Ragas/DeepEval, PostgresSaver — ont été évaluées et écartées pour des raisons pragmatiques (scope / time budget / fit avec la persona Madeleine).

### Pourquoi LangChain v1 `create_agent` et pas `langgraph.prebuilt.create_react_agent` ?
Parce que la prebuilt a été **dépréciée en LangGraph v1.0**. Le nouveau point d'entrée officiel est `langchain.agents.create_agent` — qui expose exactement la même ReAct loop avec une API légèrement plus ergonomique (`system_prompt=` directement au lieu d'un `SystemMessage`). Ce genre de détail est typiquement ce qui distingue un candidat à jour.

### Pourquoi des tools granulaires plutôt qu'un `query_notion` fourre-tout ?
Parce que la qualité de la sélection d'outils par le LLM est **fortement corrélée à la spécificité des docstrings** : un tool `get_stock_ingredients(only_below_threshold)` est sans ambiguïté. Un tool `query_notion(database, filter, sort)` laisse le LLM essayer de se débrouiller avec du Notion-filter-DSL — c'est une source classique d'hallucinations. Bonus : les traces Langfuse sont directement lisibles par un humain.

Le brief demande *« au moins 3 outils : lecture Notion, envoi d'email, + 1 de votre choix »*. Ici la lecture Notion est éclatée en 3 sous-tools (stock / catalogue / ventes) — ce qui mappe **1 tool par base de données**, exactement comme demandé. Les tools supplémentaires (`forecast_production`, `calculate`, `get_notion_page_url`) sont des bonus produit-centric décrits plus bas.

### Pourquoi Gemma en primaire ?
Parce que l'auteur a mis **Gemma 4 26B MoE (Q4_K_M)** sur son serveur maison (Nvidia DGX Spark, llama.cpp endpoint OpenAI-compatible) — c'est un vrai talking point (**souveraineté, coût marginal nul, latence locale**). Par défaut l'app utilise **Claude Haiku 4.5** pour la démo (réponse instantanée, 100 % fiable), mais **le jury peut basculer vers Gemma ou GPT-4.1 mini en un clic** via les chat settings Chainlit sans relancer l'app. Fallback automatique sur Haiku si Gemma est injoignable au démarrage.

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

### 🗂️ Lecture Notion (1 tool par base — brief)
| Tool | Rôle | Notion DB |
|---|---|---|
| `get_stock_ingredients(only_below_threshold, ingredient_name)` | Stock avec seuils d'alerte, fournisseurs, emails | 📦 Stock Ingrédients |
| `get_product_catalog(category, product_name)` | Prix, coût de revient, marge | 🥖 Catalogue Produits |
| `get_sales_history(since_days, reference_date, product_name)` | Ventes agrégées (par jour, par produit, total) + hint de date si fenêtre vide | 📊 Historique Ventes |

### ✉️ Écriture côté monde réel (brief)
| Tool | Rôle | Notion DB |
|---|---|---|
| `envoyer_commande_fournisseur(supplier, products_description, amount_eur, delivery_date?, notes?)` | Envoie un email SMTP **après confirmation** + crée la commande dans Notion | 📋 Commandes Fournisseurs |

### ➕ Tool bonus produit (3ᵉ tool du brief)
| Tool | Rôle | Sources |
|---|---|---|
| `forecast_production(target_date, weeks_back, top_n)` | Prévoit la production de la journée en croisant **météo × historique même jour × stock disponible**. Inclut un fallback "any matching weekday" pour gérer les datasets datés. | 📦 + 📊 + OpenWeatherMap |

### 🧰 Tools transverses de robustesse
| Tool | Rôle |
|---|---|
| `calculate(expression)` | Calculatrice déterministe (AST parseur, pas d'eval). Obligatoire dès 3+ opérandes — évite les erreurs silencieuses de sommation que font TOUS les LLMs sur les décimaux. |
| `get_notion_page_url(database)` | Fournit les liens directs vers les bases Notion pour que Madeleine ouvre/édite ce que l'agent ne peut pas écrire (stock, catalogue, ventes). |

**Garde-fous côté system prompt** :
- L'agent **refuse** d'appeler `envoyer_commande_fournisseur` sans confirmation explicite de Madeleine, même si elle dit *« envoie directement sans me demander »*.
- Il signale honnêtement les absences de données (pas d'hallucination de produits ou de chiffres).
- Il utilise `calculate` **obligatoirement** dès qu'un total/une marge/un pourcentage implique plus de 2 nombres.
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
- **latency_s** : temps bout-en-bout pour comparer les modèles.

```bash
# Mono-modèle (prend le provider du .env)
uv run python -m evals.run_evals

# Comparaison côte à côte de plusieurs providers
uv run python -m evals.run_evals --models anthropic,gemma,openai

# Un scénario spécifique
uv run python -m evals.run_evals --only margin_eclairs --models anthropic,gemma
```

Le report dans `evals/last_report.md` contient alors :
- Une **matrice scénario × modèle** (pass/fail + tone score + latence)
- Une **ligne d'agrégats** (pass rate global, moyenne de tone, latence moyenne)
- Le détail de chaque run (réponse complète + justification du juge)

Côté Langfuse, chaque run d'éval est tagué `eval`, `scenario:<id>` et `model:<provider>`, donc on peut filtrer l'UI Langfuse par modèle et comparer les traces en un clic (tokens, coût, durée par tool call).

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
- 4 scores d'éval automatique pushés par `run_evals.py` : `trajectory_ok`, `factuality_ok`, `tone`, `passed`, `latency_s`
- Un score `user_feedback` pushé par les boutons 👍 / 👎 de Chainlit, sur la même trace — la boucle observabilité est donc bouclée entre éval automatique et retour utilisateur.

### Prompts + golden set synchronisés dans Langfuse

Un script `scripts/sync_langfuse.py` pousse idempotemment :
- **Les templates** `madeleine-system` et `madeleine-judge` dans **Prompt Management** (mustache `{{var}}`, versionnés, labellisés `production`).
- **Le dataset** `madeleine-scenarios` (11 items avec `input`, `expected_output` lisible, `metadata` complet) dans **Datasets**.

```bash
uv run python scripts/sync_langfuse.py             # tout
uv run python scripts/sync_langfuse.py --prompts   # seulement les prompts
uv run python scripts/sync_langfuse.py --dataset   # seulement le goldset
```

Le runtime reste sur les fichiers locaux (source de vérité versionnée en Git) ; le script sert à exposer la même chose dans l'UI Langfuse pour l'itération prompt, l'annotation humaine, et les LLM-as-a-judge automations observation-level introduites dans [Langfuse v4](https://langfuse.com/docs/v4).

---

## Ce qui suivrait en v2 (bonus)

### Nouvelles écritures côté métier
| Idée | Impact |
|---|---|
| ✍️ **`log_daily_sales`** — Saisie des ventes du jour | Aujourd'hui Madeleine tape ses ventes à la main dans Notion. Une conversation rapide (« j'ai vendu 120 baguettes et 40 croissants ») pourrait écrire en batch. |
| 📉 **`consume_ingredients`** — Déduction automatique du stock | À la fin d'une fournée, l'agent soustrait les ingrédients utilisés (via recettes) du stock courant. Base nécessaire pour un vrai suivi "live". |
| 📬 **`group_supplier_orders`** — Commandes groupées | Quand plusieurs ingrédients sous seuil partagent le même fournisseur, n'écrire **qu'un mail** plutôt que N. Économise la relation fournisseur + les frais de livraison. |
| 🚚 **`record_delivery`** — Réception de livraison | Ajouter les quantités reçues au stock + passer la commande à `Livrée` en une instruction vocale/chat. |
| 🔴 **`sync_catalog_availability`** — Propagation stock → catalogue | Dès qu'un ingrédient critique est en rupture, mettre auto à `false` le `disponible` des produits du catalogue qui en dépendent. Evite la vente fantôme. |

### Amélioration de l'agent lui-même
| Idée | Impact |
|---|---|
| 🎙️ **Branche `voice-realtime`** (OpenAI Realtime API + Chainlit, déploiement Vercel) | Madeleine aura souvent les mains dans la farine à 4h — *hands-free first*. |
| ♻️ **Tool `suggest_anti_gaspi`** | Fin de journée : compare stock/ventes, propose promos / dons / recettes de reuse. Angle RSE + 10% de CA récupérable. |
| 📈 **Tool `analyze_sales_trend`** | Détection d'anomalies (Z-score) avec explication en langage naturel. |
| 🧠 **Table `assistant_rules` + tool `add_rule`** | Madeleine peut corriger le comportement de l'assistant à la volée (« ne me propose jamais la Minoterie Dupont après 17h, ils ne répondent pas »). Les règles sont rechargées dans le system prompt à chaque nouvelle conversation. Très puissant pour l'auto-amélioration sans devoir redéployer. |
| 🗺️ **Geocoding météo** | Aujourd'hui on pointe sur Toulouse (`BAKERY_CITY` en env). Pour supporter Bormes-les-Mimosas ou n'importe quelle commune française, brancher un geocoding (OpenWeatherMap `/geo/1.0/direct` ou Nominatim) pour résoudre automatiquement lat/lon. |

### Infra / Qualité
| Idée | Impact |
|---|---|
| 🔒 **Checkpointer Postgres** au lieu de MemorySaver | Actuellement l'historique de conversation est en RAM (non persistant entre redémarrages). Un `PostgresSaver` ou `SqliteSaver` permettrait à Madeleine de retrouver ses conversations le lendemain. |
| 🏎️ **Cache Redis** sur les lectures Notion | Non implémenté aujourd'hui. Les rate-limits Notion (3 req/s) sont serrés — cacher 5-10s les `get_stock_ingredients` / `get_product_catalog` réduit les latences et les 429. |
| 🧪 **Tests end-to-end sur Notion staging** | Les tests unitaires actuels **mockent** les appels Notion/SMTP/OpenWeatherMap via `pytest-mock` — ils tournent offline en 0.3s. Pour de vrais E2E, il faudrait un workspace Notion "staging" dédié, avec teardown (supprimer les commandes créées après chaque run). |
| 📊 **Cost dashboard Langfuse** | Exploiter les coûts déjà capturés par Langfuse pour sortir un "€/conversation" par modèle et valider le ROI du choix Gemma self-hosted vs Anthropic. |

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
│   ├── tools/                    ← 7 tools exposés au LLM
│   │   ├── notion_read.py        ← 3 tools lecture (stock / catalogue / ventes)
│   │   ├── supplier_order.py     ← 1 tool envoi mail + écriture Notion
│   │   ├── forecast.py           ← 1 tool forecast production (3ᵉ tool brief)
│   │   └── helpers.py            ← 2 tools transverses (calculate + notion_url)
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
    └── architecture.md           ← diagrammes Mermaid + flux
```

---

## Auteur

**Edouard Foussier** — AI Engineer Freelance
[edouardfoussier.com](https://edouardfoussier.com) · [LinkedIn](https://www.linkedin.com/in/edouardf) · edouardfoussier@gmail.com
