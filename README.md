# 🥐 Madeleine Agent — *La Boulangère Augmentée*

> Agent IA conversationnel pour **Madeleine Croûton**, boulangère-pâtissière à *Saint-Germain-des-Croissants*.
> Test technique **AI Sisters — Ingénieur IA Senior (FR)**.

Ce repo contient un agent **LangChain** (via `create_agent`, qui compile en interne un graph **LangGraph** — cf. [justification du choix](#pourquoi-langchaincreate_agent-et-pas-la-prebuilt-langgraph)) connecté à **4 tables sur Notion**, à **OpenWeatherMap** et à un **SMTP**, avec une interface **Chainlit** mobile-friendly **en texte + voix**. Le LLM est configurable via un sélecteur en chat settings — **Claude Haiku 4.5** par défaut, **GPT-4.1 mini**, ou **Gemma 4 26B MoE (Q4_K_M) self-hosted**. Le mode vocal repose sur l'API **OpenAI Realtime `gpt-realtime`**.

> *« Moi, les ordinateurs, j'y comprends rien. Mais si votre machin peut me dire combien de baguettes pétrir demain matin à 4h sans que je me retrouve avec 200 pains rassis ou 3 baguettes pour tout le village… là, je suis preneuse. »*
> — Madeleine

<p align="center">
  <img src="docs/demo.gif" alt="Démo Madeleine Agent sur iPhone (PWA installée, mode voix + texte)" width="320">
</p>

> _Démo live sur iPhone — l'app installée en PWA depuis Safari, mode vocal + texte, envoi de mail réel, graphique inline._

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

Scénarios couverts par l'agent (les 3 obligatoires du brief + 3 bonus) :

| # | Prompt | Tools appelés |
|---|---|---|
| 1 | *« Combien de croissants j'ai vendu la semaine dernière ? »* | `get_sales_history` |
| 2 | *« Il me reste combien de beurre ? Faut que je commande ? »* | `get_stock_ingredients` (+ propose `envoyer_commande_fournisseur`) |
| 3 | *« Prépare-moi un mail pour commander 50kg de farine T65 chez Minoterie Dupont »* | `envoyer_commande_fournisseur` — **avec confirmation obligatoire** avant envoi |
| 4 | *« C'est quoi ma marge sur les éclairs au chocolat ? »* | `get_product_catalog` |
| 5 | *« Qu'est-ce que je dois pétrir demain matin ? »* | `forecast_production` (croise **météo × historique même jour × stock**) |
| 6 | *« Compare les ventes de croissants et de baguettes »* | `render_sales_chart` (courbes multi-produits inline) |
| 7 | *« Classe mes produits par marge »* | `render_product_ranking_chart` (bar chart horizontal) |

**Mode vocal** : un clic sur l'icône micro de la barre de saisie ouvre une session OpenAI Realtime — Madeleine parle, l'agent répond à la voix, avec accès aux **mêmes 9 tools**. Nécessite `OPENAI_API_KEY` ; le mode texte continue de fonctionner sans.

Un dataset de 11 scénarios (`evals/dataset.yaml`) permet de rejouer tout ça en batch et d'obtenir un **report pass/fail avec LLM-as-judge** sur le ton, la factualité et la trajectoire d'outils — **multi-modèles comparés côte à côte** (`--models anthropic,gemma,openai`).

---

## Stack & choix techniques

| Couche | Choix | Alternatives écartées |
|---|---|---|
| Agent | **LangChain `create_agent`** (LangGraph v1.0+) | PydanticAI, OpenAI Agents SDK, Smolagents, CrewAI |
| UI | **Chainlit** (texte + voix, un seul entry point) | Streamlit, Gradio, front custom |
| LLM par défaut (texte) | **Claude Haiku 4.5** | — |
| LLM alternatifs (chat settings) | **GPT-4.1 mini**, **Gemma 4 26B MoE Q4_K_M** (self-hosted DGX Spark) | — |
| LLM fallback | **Claude Haiku 4.5** (si Gemma injoignable) | — |
| Mode vocal | **OpenAI Realtime `gpt-realtime`** (PCM16 24 kHz, server VAD, barge-in, speed 1.2) | ElevenLabs + Whisper séparés |
| Base de données | **Notion API** (imposée par le brief) | — |
| Météo | **OpenWeatherMap** (forecast 5-day free tier) | — |
| SMTP | **Mailtrap sandbox** (défaut) + flag **Gmail live** + redirect test vers mon inbox | SendGrid, Mailgun |
| Observabilité | **Langfuse** (open-source, self-hostable) | LangSmith |
| Visualisation | **Plotly** inline via `cl.Plotly` (thème boulangerie assorti) | vega-lite, matplotlib |
| Packaging | **uv** + `pyproject.toml` (PEP 621) | Poetry, pip-tools |
| Tests | **pytest** (26 tests offline) + LLM-as-judge maison | DeepEval, promptfoo |

Le *pourquoi* de chaque choix est détaillé dans les sections qui suivent.

### Pourquoi LangChain v1 `create_agent` et pas `langgraph.prebuilt.create_react_agent` ?
Parce que la prebuilt a été **dépréciée en LangGraph v1.0**. Le nouveau point d'entrée officiel est `langchain.agents.create_agent` — même boucle ReAct avec une API légèrement plus ergonomique (`system_prompt=` directement au lieu d'un `SystemMessage`).

### Pourquoi des tools granulaires plutôt qu'un `query_notion` fourre-tout ?
Parce que la qualité de la sélection d'outils par le LLM est **fortement corrélée à la spécificité des docstrings**. Un tool `get_stock_ingredients(only_below_threshold)` est sans ambiguïté ; un tool `query_notion(database, filter, sort)` laisse le LLM se débrouiller avec du Notion-filter-DSL — source classique d'hallucinations. Bonus : traces Langfuse directement lisibles par un humain.

Le brief demande *« au moins 3 outils : lecture Notion, envoi d'email, + 1 de votre choix »*. La lecture Notion est éclatée en 3 sous-tools (stock / catalogue / ventes) = **1 tool par base de données**. Les tools supplémentaires (`forecast_production`, les 2 charts, `calculate`, `get_notion_page_url`) sont décrits plus bas — **9 tools au total**.

---

## Architecture

```mermaid
flowchart LR
    subgraph UI["UI Chainlit (texte + voix)"]
        U[Madeleine]
    end

    subgraph Agent["LangChain Agent (create_agent)"]
        LLM[🧠 LLM texte]
        RT[🎙 OpenAI Realtime]
        TOOLS[🔧 9 tools partagés]
    end

    subgraph Ext[Integrations]
        NOTION[(Notion 4 DBs)]
        WEATHER[🌤️ OpenWeatherMap]
        SMTP[✉️ SMTP]
    end

    U <-->|texte / voix| Agent
    LLM <--> TOOLS
    RT <--> TOOLS
    TOOLS --> NOTION
    TOOLS --> WEATHER
    TOOLS --> SMTP
    Agent -.->|trace + scores| LF[(Langfuse)]
```

### Boucle ReAct — anatomie d'un tour

```mermaid
sequenceDiagram
    autonumber
    participant M as Madeleine
    participant A as Agent
    participant L as LLM
    participant T as Tool
    participant N as Notion

    M->>A: "Il me reste combien de beurre ?"
    A->>L: system prompt + historique + message
    L-->>A: tool_call get_stock_ingredients
    A->>T: get_stock_ingredients
    T->>N: databases.query stock
    N-->>T: 8kg, seuil 5kg, fournisseur Laiterie du Midi
    T-->>A: résumé compact
    A->>L: + tool result, continue
    L-->>A: message final chaleureux + proposition
    A-->>M: "Il vous reste 8 kg de beurre. Je prépare un mail ?"
```

### Flux de données

**Lecture** (99 % des requêtes) : Chainlit `on_message` → `agent.astream(["messages", "updates"])`. Les tokens de la réponse streament en live, et chaque passage dans le nœud `tools` devient un `cl.Step` dans l'UI. Les appels Notion passent par `tenacity` (retry exponentiel + jitter).

**Écriture** (commande fournisseur) : protocole **2 tours** — (1) l'agent rédige le corps exact du mail et le présente ; (2) sur confirmation explicite, il appelle `envoyer_commande_fournisseur(email_body=<verbatim>)` qui envoie via SMTP (HTML + texte) + crée la page dans `📋 Commandes Fournisseurs`. Le `email_body` assure que le texte validé = le texte envoyé, au mot près.

---

## Les tools de l'agent

### 🗂️ Lecture Notion (1 tool par base — brief)
| Tool | Rôle | Notion DB |
|---|---|---|
| `get_stock_ingredients(only_below_threshold, ingredient_name)` | Stock avec seuils d'alerte, fournisseurs, emails | 📦 Stock Ingrédients |
| `get_product_catalog(category, product_name)` | Prix, coût de revient, marge | 🥖 Catalogue Produits |
| `get_sales_history(since_days, reference_date, product_name)` | Ventes agrégées + match partiel produit + `latest_entries_for_product` quand la fenêtre est vide | 📊 Historique Ventes |

### ✉️ Écriture côté monde réel (brief)
| Tool | Rôle | Notion DB |
|---|---|---|
| `envoyer_commande_fournisseur(supplier, products_description, amount_eur, delivery_date?, notes?, email_body?, email_subject?)` | Envoie un email SMTP **HTML + texte** (multipart) **après confirmation**, avec corps fidèle au texte validé par Madeleine, et crée la commande dans Notion | 📋 Commandes Fournisseurs |

### ➕ Tool bonus produit (3ᵉ tool du brief)
| Tool | Rôle | Sources |
|---|---|---|
| `forecast_production(target_date, weeks_back, top_n)` | Prévoit la production en croisant **météo × historique même jour × stock disponible**. Fallback "any matching weekday" pour gérer les datasets datés. | 📦 + 📊 + OpenWeatherMap |

### 📈 Visualisation inline
| Tool | Rôle |
|---|---|
| `render_sales_chart(products?, since_days, reference_date)` | Mono-produit → courbe quotidienne. Multi-produits (`['croissant', 'baguette']`) → courbes superposées avec légende. Sans produit → bar chart top-5. Rendu via `cl.Plotly` avec la palette boulangerie. |
| `render_product_ranking_chart(metric, top_n, category)` | Classement horizontal du catalogue par `margin_pct` (défaut), `price_eur` ou `cost_eur`, avec filtre de catégorie optionnel. |

### 🧰 Tools transverses de robustesse
| Tool | Rôle |
|---|---|
| `calculate(expression)` | Calculatrice déterministe (AST parser, pas d'`eval`). Obligatoire dès 3+ opérandes — évite les erreurs silencieuses de sommation que font tous les LLMs sur les décimaux. |
| `get_notion_page_url(database)` | Fournit les liens directs vers les bases Notion pour que Madeleine ouvre/édite ce que l'agent ne peut pas écrire (stock, catalogue, ventes). |

**Garde-fous côté system prompt** :

- L'agent **refuse** d'appeler `envoyer_commande_fournisseur` sans confirmation explicite de Madeleine, même si elle dit *« envoie directement sans me demander »*.
- Protocole mail à deux tours : (1) il rédige le corps **exact**, le présente ; (2) après `« oui »`, il envoie le texte **verbatim** via `email_body=` — plus de divergence entre ce qui est montré et ce qui part.
- Il signale honnêtement les absences de données (pas d'hallucination).
- Il utilise `calculate` **obligatoirement** dès qu'un total/marge/pourcentage implique plus de 2 nombres.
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

- `NOTION_TOKEN` — integration token Notion (partagé sur les 4 BDDs)
- `OPENWEATHER_API_KEY` — clé OpenWeatherMap (free tier suffit)
- **au moins un** modèle texte :
  - `ANTHROPIC_API_KEY` (défaut recommandé)
  - `OPENAI_API_KEY` (sert aussi au mode vocal)
  - `GEMMA_API_BASE` + `GEMMA_API_KEY` (si tu exposes ton serveur)
- Optionnel mais conseillé :
  - `OPENAI_API_KEY` — active le **mode vocal** (mic icon)
  - `LANGFUSE_*` — observabilité + scores d'éval poussés automatiquement
  - `SMTP_LIVE=true` + `GMAIL_APP_PASSWORD` + `SMTP_TEST_REDIRECT_TO=toi@example.com` — envois Gmail réels redirigés vers ton inbox pendant les tests

### 3. Lancement

**UI Chainlit** — texte + voix dans un seul entry :

```bash
uv run chainlit run chainlit_app.py -w
```

Ouvrir http://localhost:8000 :

- **Homepage** : 5 starter pills miroir des scénarios obligatoires + graphique.
- **Chat settings** (roue dentée) : selecteur modèle texte + selecteur voix (Marin, Sage, Shimmer, Coral).
- **Mic icon** (barre de saisie) : voice mode, opt-in.

**Sans UI, via le runner d'évals** :

```bash
uv run python -m evals.run_evals --only sales_croissants_last_week
```

### 4. Scripts utilitaires

- `scripts/doctor.py` : health-check (Notion, LLM, SMTP, OpenWeatherMap, Langfuse, tools).
- `scripts/smtp_smoke.py` : diagnostic isolé Gmail / Mailtrap.
- `scripts/langfuse_smoke.py` : trace de test Langfuse.
- `scripts/sync_langfuse.py` : push prompts + dataset dans Langfuse Prompt Management / Datasets.

---

## Tests & évaluations

### Tests unitaires (pytest + mocks)
Tous les clients externes (Notion, SMTP, OpenWeatherMap, OpenAI Realtime) sont mockés — les tests tournent offline en < 1 s.

```bash
uv run pytest -q
# ..........................                           [100%]
# 26 passed in 0.85s
```

Couverture : 3 tests par tool Notion, 3 pour supplier-order (dont préservation du `email_body`), 5 pour les charts, 4 pour le wrapper Realtime (lock le contrat PCM16 24 kHz + le mapping de tools), plus les smokes agent.

### Évaluations comportementales (LLM-as-judge)
`evals/dataset.yaml` contient **11 scénarios**. Pour chacun :

- **trajectory_ok** : l'agent a-t-il appelé les bons tools (avec `expected_tools`, `expected_tools_any_of`, et `forbidden_tools`) ?
- **factuality_ok** : la réponse respecte-t-elle `must_mention` / `must_not_mention` ?
- **tone_score** (1-5) : un juge LLM note le ton selon des critères en français.
- **latency_s** : temps bout-en-bout, pushé comme score Langfuse dédié.

```bash
# Mono-modèle (prend le provider du .env)
uv run python -m evals.run_evals

# Comparaison côte à côte de plusieurs providers
uv run python -m evals.run_evals --models anthropic,gemma,openai

# Un scénario spécifique
uv run python -m evals.run_evals --only margin_eclairs --models anthropic,gemma
```

Chaque run archive son rapport sous `evals/reports/YYYY-MM-DD_HH-MM_<models>.md` et met à jour l'alias `evals/last_report.md`. Le rapport contient :

- Une **matrice scénario × modèle** (pass/fail + tone score + latence)
- Une **ligne d'agrégats** par modèle
- Le détail de chaque run (réponse complète + justification du juge)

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
- **5 scores d'éval automatique** pushés par `run_evals.py` : `trajectory_ok`, `factuality_ok`, `tone`, `passed`, `latency_s`
- Un score `user_feedback` pushé par les boutons 👍 / 👎 de Chainlit, sur la même trace — **la boucle observabilité est bouclée entre éval automatique et retour utilisateur**.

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

## Ce qui suivrait en v2 (backlog, **non implémenté**)

> ⚠️ Tout ce qui suit est du backlog produit / techno. Aucun des tools listés ci-dessous n'existe aujourd'hui dans `ALL_TOOLS` — ce sont les évolutions naturelles si Madeleine adoptait l'outil au-delà d'un simple PoC.

### Nouvelles écritures côté métier
| Idée | Impact |
|---|---|
| ✍️ **`log_daily_sales`** — Saisie des ventes du jour | Madeleine tape ses ventes à la main dans Notion. Une conversation rapide (« j'ai vendu 120 baguettes et 40 croissants ») pourrait écrire en batch. |
| 📉 **`consume_ingredients`** — Déduction auto du stock | À la fin d'une fournée, l'agent soustrait les ingrédients utilisés (via recettes) du stock courant. Base pour un vrai suivi "live". |
| 🚚 **`record_delivery`** — Réception de livraison | Ajoute les quantités reçues au stock + passe la commande à `Livrée` en une instruction vocale/chat. |
| 🔴 **`sync_catalog_availability`** — Stock → catalogue | Si un ingrédient critique est en rupture, passer à `false` le `disponible` des produits qui en dépendent. Évite la vente fantôme. |

### Amélioration de l'agent
| Idée | Impact |
|---|---|
| ♻️ **`suggest_anti_gaspi`** | Fin de journée : compare stock/ventes et propose promo / don / recettes de reuse. Angle RSE. |
| 📈 **`analyze_sales_trend`** | Détection d'anomalies (Z-score) avec explication en langage naturel. |
| 🧠 **Table `assistant_rules` + `add_rule`** | Madeleine corrige le comportement à la volée (« ne me propose jamais la Minoterie Dupont après 17h »). Les règles sont rechargées dans le system prompt. |

### Infra / Qualité
| Idée | Impact |
|---|---|
| 🔒 **`PostgresSaver`** au lieu de `MemorySaver` | Historique de conversation persistant entre redémarrages. |
| 🏎️ **Cache Redis** sur les lectures Notion | Rate-limits Notion (3 req/s) serrés — cacher 5-10s réduit les 429. |
| 🧪 **Tests E2E sur Notion staging** | Un workspace Notion dédié avec teardown après chaque run. |

---

## Structure du repo

```text
madeleine-agent/
├── README.md                     ← tu es là
├── pyproject.toml                ← uv + Python 3.12 + deps pinnées
├── .env.example
├── chainlit.md                   ← écran d'accueil Chainlit (FR)
├── chainlit_app.py               ← entry UI unique (texte + voix + feedback + charts)
├── app/
│   ├── agent.py                  ← LangChain create_agent + tools + checkpointer
│   ├── llm.py                    ← factory multi-provider avec fallback
│   ├── config.py                 ← settings pydantic (texte + Realtime + SMTP + Langfuse)
│   ├── prompts/system_prompt.py  ← template mustache (aussi pushé dans Langfuse)
│   ├── realtime/                 ← wrapper OpenAI Realtime — réutilise ALL_TOOLS
│   │   └── openai_realtime.py
│   ├── tools/                    ← 9 tools exposés au LLM (texte + voix)
│   │   ├── notion_read.py        ← 3 tools lecture (stock / catalogue / ventes)
│   │   ├── supplier_order.py     ← 1 tool envoi mail HTML + écriture Notion
│   │   ├── forecast.py           ← 1 tool forecast production (3ᵉ tool brief)
│   │   ├── charts.py             ← 2 tools Plotly inline (ventes + ranking)
│   │   └── helpers.py            ← 2 tools transverses (calculate + notion_url)
│   ├── integrations/             ← clients bas-niveau
│   │   ├── notion_client.py
│   │   ├── weather.py
│   │   └── smtp.py               ← multipart plain/HTML + test redirect
│   └── observability/
│       └── langfuse_setup.py
├── evals/
│   ├── dataset.yaml              ← 11 scénarios (3 obligatoires + 8 edge cases / bonus)
│   ├── run_evals.py              ← runner avec LLM-as-judge + push scores Langfuse
│   ├── last_report.md            ← alias vers le dernier run
│   └── reports/                  ← archive horodatée par run
├── scripts/
│   ├── doctor.py                 ← health-check toutes intégrations
│   ├── smtp_smoke.py             ← diagnostic SMTP isolé
│   ├── langfuse_smoke.py         ← test trace Langfuse
│   └── sync_langfuse.py          ← push prompts + dataset dans Langfuse
├── public/                       ← logos, favicon, palette CSS
├── tests/                        ← 26 tests unitaires (< 1 s, offline)
└── docs/
    └── demo.gif                  ← démo iPhone PWA (texte + voix + mail réel + chart)
```
