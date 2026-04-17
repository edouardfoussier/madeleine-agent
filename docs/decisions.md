# Architecture Decision Records (ADR)

Court, daté, daté, décisif. Documente les choix clés du projet.

---

## ADR-001 — Framework agent : LangChain `create_agent` (LangGraph v1)
**Date** : 2026-04-17 — **Statut** : Accepté

### Contexte
Le brief autorise LangChain, LangGraph, CrewAI, Smolagents, ou n'importe quel framework open source. Le livrable attendu est un agent conversationnel avec tool calling.

### Alternatives considérées

| Option | Pour | Contre |
|---|---|---|
| **LangChain `create_agent` (LangGraph v1)** ✅ | Industry-standard, streaming/checkpointer natifs, matches la stack affichée par AI Sisters, écosystème Chainlit/Langfuse mature | Légère abstraction sur du code qu'on pourrait écrire à la main |
| PydanticAI | Très propre, typage strict, ergo moderne | Écosystème plus jeune, moins de tuto/intégrations |
| OpenAI Agents SDK | Handoffs simples, léger | Couplage fort à OpenAI paradigm |
| Smolagents (HF) | "Code agent" fun et léger | Mécaniques différentes (Python exec) et moins battle-tested |
| CrewAI | Multi-agents role-play | Overkill pour 1 agent single-turn à tool calls |

### Décision
**LangChain `create_agent`** (nouveau import `from langchain.agents import create_agent`, remplace le legacy `langgraph.prebuilt.create_react_agent` déprécié en LangGraph v1.0).

### Conséquences
- Boucle ReAct propre, streaming par défaut.
- On bénéficie immédiatement du checkpointer → utile pour extension multi-turn.
- Un message en démo à connaître : *"J'ai choisi l'API à jour de v1.0, la prebuilt legacy est dépréciée."*

---

## ADR-002 — Provider LLM : Gemma 26B (self-hosted) en primaire, Claude Haiku en fallback
**Date** : 2026-04-17 — **Statut** : Accepté

### Contexte
Le candidat dispose d'un serveur perso hébergeant Gemma via llama.cpp avec endpoint OpenAI-compatible. C'est un talking point fort (souveraineté, coût, home lab). Mais le tool-calling sur ces runtimes est parfois bancal.

### Décision
- **Primaire** : `gemma-26b` via OpenAI-compatible endpoint.
- **Fallback** : `claude-haiku-4-5` (ultra fiable sur le tool-calling FR).
- Un switch en env var (`LLM_PROVIDER`) permet de basculer sans toucher au code.
- Si le serveur Gemma échoue à l'initialisation, log warning et bascule immédiate sur Claude (cf. `app/llm.py`).

### Conséquences
- Aucun risque de blocage à la démo live : la clé `ANTHROPIC_API_KEY` suffit.
- On démontre une sensibilité prod/coût/souveraineté qu'un senior doit avoir.

---

## ADR-003 — UI : Chainlit (pas Streamlit, pas un front custom)
**Date** : 2026-04-17 — **Statut** : Accepté

### Contexte
L'UI doit être *mobile-friendly, chat-first, user-friendly pour une boulangère qui n'y connaît rien*. Options : Streamlit / Gradio / Chainlit / front custom (Next.js).

### Décision
**Chainlit**.

### Justification
- Chat-first par nature (Streamlit/Gradio l'ont en bolt-on).
- Streaming natif + affichage des tool calls en steps collapsibles.
- Mobile-responsive out-of-the-box.
- Starters (prompts pré-remplis) = onboarding instantané pour Madeleine.
- Supporte la **Realtime API OpenAI** → prêt pour le bonus voice sans refonte.
- Un front custom aurait coûté 2 jours pour +0 point sur les critères d'évaluation.

---

## ADR-004 — Observabilité : Langfuse (pas LangSmith)
**Date** : 2026-04-17 — **Statut** : Accepté

### Décision
**Langfuse** (optionnel, désactivé par défaut via `LANGFUSE_ENABLED=false`).

### Justification
- Open-source et self-hostable → aligné avec la contrainte "stack open source" du brief (LangSmith est closed-source).
- Features équivalentes pour notre besoin : traces, datasets, prompt playground, scores.
- Argument RGPD/souveraineté cohérent avec un client français.
- L'intégration est un simple callback LangChain → zéro verrouillage.

---

## ADR-005 — SMTP : Mailtrap sandbox par défaut, Gmail réel derrière un flag
**Date** : 2026-04-17 — **Statut** : Accepté

### Contexte
L'envoi d'email fournisseur doit être **réel** (SMTP) selon le brief. Mais pendant la démo et les tests, on ne veut pas polluer de vraies boîtes mail.

### Décision
- Par défaut : `SMTP_HOST=sandbox.smtp.mailtrap.io`, les emails sont interceptés, consultables sur l'UI Mailtrap.
- Flag `SMTP_LIVE=true` → route vers Gmail SMTP (requiert un app password).
- Le brief accepte explicitement "Mailtrap ou autre" → on est dans les clous.

### Conséquences
- Démo 100% safe par défaut.
- Si AI Sisters veut voir un vrai envoi pendant le Q&A, on flip le flag et on a un vrai send.

---

## ADR-006 — 3ème tool : prévision de production
**Date** : 2026-04-17 — **Statut** : Accepté

### Décision
Le 3ème tool (libre) est `forecast_production` (combine météo + historique même jour + stock).

### Justification
- **Répond littéralement à la phrase d'accroche de Madeleine** : *"combien de baguettes pétrir demain matin à 4h ?"*
- Force l'agent à **orchestrer** plusieurs sources (= le cœur du ReAct qu'on veut montrer).
- Le résultat est **actionnable** pour Madeleine = business sense démontré.
- Le 3ème tool n'est pas juste cosmétique — il fait bouger la décision business.

### Alternatives envisagées (pour la discussion Q&A)
- **Anti-gaspi fin de journée** (RSE, compare stock vs ventes, suggère promo/don) — super pertinent business, gardé comme proposition v2.
- Détection d'anomalies ventes (Z-score + explication LLM) — moins immédiatement utile.
