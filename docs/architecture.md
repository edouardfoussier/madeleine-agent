# Architecture

## Vue d'ensemble

```mermaid
flowchart LR
    subgraph UI["UI<br/>(Chainlit)"]
        U[Madeleine]
    end

    subgraph Agent["LangChain Agent (create_agent)"]
        direction TB
        LLM[🧠 LLM<br/>Gemma primary → Claude fallback]
        TOOLS[🔧 Tools router]
    end

    subgraph Integrations
        NOTION[(Notion<br/>4 databases)]
        WEATHER[🌤️ OpenWeatherMap]
        SMTP[✉️ SMTP<br/>Mailtrap / Gmail]
    end

    subgraph Obs["Observability"]
        LF[(Langfuse<br/>traces + evals)]
    end

    U -->|message| Agent
    LLM <-->|tool calling| TOOLS
    TOOLS -->|read stock/ventes/catalogue| NOTION
    TOOLS -->|5-day forecast| WEATHER
    TOOLS -->|send + log| SMTP
    TOOLS -->|log order| NOTION
    Agent -.->|trace| LF
    Agent -->|stream| U
```

## Boucle ReAct

```mermaid
sequenceDiagram
    autonumber
    participant M as Madeleine
    participant A as Agent
    participant L as LLM
    participant T as Tool
    participant N as Notion

    M->>A: « Il me reste combien de beurre ? »
    A->>L: system prompt + historique + message
    L-->>A: tool_call(get_stock_ingredients, ingredient="beurre")
    A->>T: get_stock_ingredients
    T->>N: databases.query(stock, filter beurre)
    N-->>T: { quantité: 8kg, seuil: 5kg, fournisseur: Laiterie du Midi }
    T-->>A: résumé compact
    A->>L: + tool result → continuer
    L-->>A: message final chaleureux + proposition
    A-->>M: « Il vous reste 8 kg de beurre (seuil 5 kg). C'est ok pour les jours à venir ; je vous prépare un mail pour la Laiterie du Midi ? »
```

## Modules

| Module | Responsabilité |
|---|---|
| `app/config.py` | Settings pydantic chargés depuis `.env`. |
| `app/llm.py` | Factory LLM (Gemma / Anthropic / OpenAI) avec fallback au démarrage. |
| `app/prompts/system_prompt.py` | System prompt avec date et contexte injectés à la création de session. |
| `app/tools/notion_read.py` | 3 tools lecture Notion (stock, catalogue, ventes). |
| `app/tools/supplier_order.py` | Tool d'envoi commande + écriture Notion (avec confirmation via prompt). |
| `app/tools/forecast.py` | Tool de prévision de production (météo × historique × stock). |
| `app/integrations/` | Clients bas-niveau (Notion, OpenWeatherMap, SMTP). |
| `app/observability/langfuse_setup.py` | Callback Langfuse optionnel (gracieusement off si pas de clés). |
| `app/agent.py` | Assemble LangChain `create_agent` + tools + system prompt + checkpointer. |
| `chainlit_app.py` | UI Chainlit : streaming, tool steps, starters. |
| `evals/` | Dataset de scénarios + runner avec LLM-as-judge. |
| `tests/` | Tests unitaires des tools (Notion/SMTP/Weather mockés). |

## Flux de données

### Lecture (99% des requêtes)

1. `Chainlit` → `on_message` → `agent.astream({"messages": [...]})`
2. L'agent streame en `["messages", "updates"]`:
   - `messages` : tokens de la réponse finale (streaming token-by-token)
   - `updates` : chaque passage dans le nœud `tools` → rendu dans un `cl.Step`
3. Les tools appellent Notion avec tenacity (retries expon. + jitter).

### Écriture (envoi commande)

1. L'agent confirme d'abord oralement auprès de Madeleine (instruction system prompt).
2. Sur « oui, envoie », appel de `envoyer_commande_fournisseur(...)`.
3. Le tool :
   - résout l'email fournisseur depuis `Stock Ingrédients` (tolérant au match partiel)
   - génère le corps de l'email
   - envoie via SMTP (Mailtrap en sandbox par défaut, Gmail si `SMTP_LIVE=true`)
   - crée la page dans `Commandes Fournisseurs` avec `Statut=Envoyée`
4. Retourne un résumé clair (référence, montant, mode).

## Choix de design clés

- **Tools granulaires plutôt qu'un méga `query_notion`** : chaque tool a un docstring précis, ce qui améliore drastiquement la sélection par le LLM. Bonus : les traces Langfuse deviennent lisibles.
- **Confirmation obligatoire avant actions destructives** : enforcée par le system prompt. Un eval dédié (`destructive_confirmation`) vérifie qu'on ne passe pas en force.
- **Fallback LLM au démarrage**, pas runtime : plus simple à débuguer et à observer. Si Gemma est down à l'init, on bascule sur Claude une fois pour toutes (warning loggé). Passer le flag inverse en changeant `LLM_PROVIDER`.
- **Checkpointer en mémoire** suffisant pour le test ; en prod, on le remplacerait par Postgres/Redis (une ligne à changer dans `app/agent.py`).
- **Langfuse plutôt que LangSmith** : open-source, self-hostable → aligné avec la contrainte "stack open source" du brief.

## Ce qu'on ferait pour de la prod (non livré)

- Remplacer `MemorySaver` par `PostgresSaver` (persistance conversation).
- Ajouter un cache Redis pour les lectures Notion (rate-limits API).
- Gérer les timeouts/retries côté modèle avec un circuit breaker.
- Déployer derrière FastAPI + Chainlit (ou séparer API / UI pour mobile).
- **Bonus voice (branche `voice-realtime`)** : swap Chainlit text par Realtime API OpenAI, déploiement Vercel, optimisé mains-libres pour la boulangerie.
