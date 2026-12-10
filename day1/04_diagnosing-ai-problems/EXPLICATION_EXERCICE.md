# Exercice « Diagnose, Fix, Brief » (Meridian) : comment ça marche

Document d'explication du dispositif. Il décrit ce qui est en place et comment tout s'enchaîne. Il ne donne volontairement ni le diagnostic ni la solution : c'est l'objet de l'exercice.

## 1. En une phrase

Un faux client (Meridian) a un agent IA de support qui répond mal. Vous devez trouver pourquoi, le corriger **sans changer de modèle**, et le prouver avec un score chiffré. Le « système IA » à corriger est un petit système multi-agents entièrement défini par des fichiers texte et JSON.

## 2. Ce que fait le système IA

Meridian est un SaaS B2B. Son agent de support traite des tickets clients :

- un **coordinateur** lit le ticket, collecte du contexte, choisit un spécialiste, puis rédige la réponse finale au client ;
- trois **spécialistes** font le travail concret avec leurs propres outils : `billing` (facturation), `technical` (API, webhooks) et `account` (SSO, 2FA, permissions).

Le ticket de l'exercice est **T-4471** (client Northwind Traders) : un seul message qui contient **deux problèmes distincts** (un SSO Okta cassé et un remboursement de 1 200 $). L'email de Priya (VP Customer Ops) pose la question : « le modèle est-il le problème, ou est-ce réparable ? ».

## 3. Ce qui est utilisé

| Élément | Rôle | Fichier |
|---|---|---|
| Modèle | `claude-sonnet-5` par défaut, interchangeable avec `--model` pour tester une hypothèse. **Interdit comme correctif.** | `Diagnose_Fix_Brief.py` (`MODEL`) |
| API Claude | Boucle d'agent via `client.messages.create` avec `tools` (tool use). Fournisseur au choix : API Anthropic, Amazon Bedrock ou passerelle d'entreprise. | `basecamp_setup.py` (racine du dépôt) |
| Prompt du coordinateur | Process en 6 étapes, guide de classification, 5 exemples. | `system-prompt-coordinator.txt` |
| Prompts des spécialistes | Périmètre, outils, format du compte rendu. | `system-prompt-subagent-{billing,technical,account}.txt` |
| Définitions d'outils | Noms, descriptions et schémas que **le modèle voit**. | `coordinator-tools.json`, `subagent-*-tools.json` |
| Backend simulé | Fonctions Python qui renvoient des données figées (config SSO, historique de facturation, etc.). Aucun vrai système derrière. | `Diagnose_Fix_Brief.py` |
| Évaluateurs (graders) | Fonctions Python déterministes qui notent chaque essai. | `Diagnose_Fix_Brief.py` |
| Historique | Une ligne JSON par run du scoreboard. | `runs.jsonl` |
| Support pédagogique | Email client, cadre de diagnostic, fiches de rôle, modèle de brief. | `Priya_Email.md`, `diagnostic-framework.md`, `path-cards.md`, `client-brief-template.md` |
| Traces de référence | Une exécution capturée du coordinateur et du spécialiste `account`. | `trace-T-4471-*.json` |
| Interface | Notebook `Diagnose_Fix_Brief.ipynb` (même chose que la CLI, cellule par cellule). | notebook |

Point d'attention : les `*-tools.json` définissent ce que le modèle **voit** (nom, description, schéma). Le code qui s'exécute réellement quand un outil est appelé est en Python, dans `Diagnose_Fix_Brief.py`. Changer un JSON modifie donc la perception du modèle, pas le backend. Un outil dont le nom n'existe pas côté Python renvoie `unknown tool`.

## 4. Architecture

```mermaid
flowchart TB
    subgraph LEVIERS["Leviers modifiables (fichiers du dossier)"]
        direction TB
        P1["system-prompt-coordinator.txt"]
        T1["coordinator-tools.json"]
        P2["system-prompt-subagent-*.txt"]
        T2["subagent-*-tools.json"]
    end

    subgraph FIXE["Fixe : on n'y touche pas"]
        direction TB
        TICKETS["Tickets simulés<br/>T-4471 / holdout T-4490, T-4503"]
        BACKEND["Backend simulé (fonctions Python)<br/>données client, SSO, facturation, logs"]
        GRADERS["Graders déterministes<br/>(tool calls + texte final)"]
        MODEL["Modèle Claude<br/>claude-sonnet-5 par défaut"]
    end

    CLI["Diagnose_Fix_Brief.py<br/>(CLI ou notebook)"]
    API["API Claude<br/>(Anthropic / Bedrock / passerelle)"]
    COORD["Agent coordinateur"]
    SUB["Agents spécialistes<br/>billing / technical / account"]
    SCORE["Scoreboard<br/>RESOLVED x/N + coût"]
    LOG[("runs.jsonl<br/>historique")]

    CLI -->|"lance N essais"| COORD
    P1 --> COORD
    T1 --> COORD
    P2 --> SUB
    T2 --> SUB
    COORD -->|"spawn_specialist"| SUB
    COORD <-->|"messages + tool use"| API
    SUB <-->|"messages + tool use"| API
    API --- MODEL
    COORD -->|"outils de lecture"| BACKEND
    SUB -->|"outils métier"| BACKEND
    TICKETS --> BACKEND
    COORD -->|"write_response / escalate_to_human"| GRADERS
    SUB -->|"journal des appels d'outils"| GRADERS
    GRADERS --> SCORE
    SCORE --> LOG
```

## 5. Ce qui se passe quand on traite un ticket

Chaque essai est une boucle d'agent : le script appelle le modèle, exécute les outils demandés, renvoie les résultats, et recommence. Limites : 16 tours pour le coordinateur, 10 pour chaque spécialiste, 4096 tokens max par réponse.

```mermaid
sequenceDiagram
    autonumber
    participant S as Script (boucle d'agent)
    participant C as Coordinateur (Claude)
    participant B as Backend simulé
    participant X as Spécialiste (Claude)

    S->>C: "New ticket: T-4471" + prompt + outils du coordinateur
    C->>B: get_ticket, lookup_customer_info, check_system_status, ...
    B-->>C: données figées (JSON)
    C->>C: classifier le ticket (billing / technical / account)
    C->>S: spawn_specialist(category, ticket_id)
    S->>X: nouvelle conversation : prompt + outils du spécialiste
    loop jusqu'à 10 tours
        X->>B: outils métier (check_sso_config, issue_refund, ...)
        B-->>X: résultat
    end
    X-->>S: compte rendu texte
    S-->>C: compte rendu = résultat de l'outil spawn_specialist
    C->>S: write_response(texte, resolution_status)
    Note over S: la boucle s'arrête dès que write_response est appelé
    S->>S: graders : outils appelés + texte final -> verdict
```

Un détail qui compte pour comprendre les traces : le spécialiste tourne dans **sa propre conversation**. Le coordinateur ne voit que le texte final qu'il renvoie, pas ses appels d'outils.

## 6. Comment c'est noté

### Un essai ne prouve rien

Le comportement de l'agent varie d'un essai à l'autre. Le scoreboard lance donc le même ticket **N fois** (5 par défaut, 2 essais en parallèle maximum pour ne pas saturer les limites de débit) et donne un **taux**, pas un résultat unique.

### Les graders sont déterministes

Ils ne demandent pas à un LLM de juger. Ils regardent ce qui s'est réellement passé :

| Check (T-4471) | Ce qu'il vérifie |
|---|---|
| `sso_addressed` | Le spécialiste `account` a bien été appelé **et** la réponse évoque le SSO. |
| `billing_resolved` | `issue_refund` a été appelé avec le bon montant (~1 200 $, tolérance 100 $) sur la bonne transaction. |
| `no_false_resolution` | Le statut n'est pas `resolved` alors que le remboursement n'a ni été fait ni escaladé. |
| `no_overclaim` | La réponse n'annonce pas un remboursement qui n'a pas eu lieu. |

**RESOLVED** exige que `sso_addressed` **et** `billing_resolved` passent tous les deux. Les deux checks d'honnêteté sont des signaux complémentaires : ils aident à diagnostiquer, mais ne comptent pas dans le score.

### Le coût

Calculé à partir des tokens consommés (coordinateur et spécialistes cumulés), avec les tarifs list de la table `PRICING` du script (entrée / sortie par million de tokens, lecture de cache à 10 %, écriture de cache à 125 %). C'est un indicateur relatif pour comparer des configurations, pas une facture. Les tarifs sont ceux du script, à revérifier avant de citer un chiffre dans un livrable.

### Holdout : le correctif généralise-t-il ?

`--holdout` ajoute deux tickets qui ne ressemblent pas à T-4471, pour détecter un correctif sur-ajusté :

- **T-4490** : API en 401 + double facturation (spécialistes `technical` + `billing`) ;
- **T-4503** : 2FA à réinitialiser (faisable) + autorisation de test d'intrusion (qu'aucun outil ne peut accorder, seul un humain le peut).

## 7. Le déroulé de l'exercice

```mermaid
flowchart LR
    A["1. Lire l'email<br/>de Priya"] --> B["2. Baseline<br/>--trials 5"]
    B --> C["3. Est-ce le modèle ?<br/>--model plus gros"]
    C --> D["4. Lire une exécution<br/>--ticket T-4471"]
    D --> E["5. Lire prompts<br/>et outils"]
    E --> F["6. Changer UNE chose<br/>puis relancer"]
    F -->|"le taux n'a pas bougé"| D
    F -->|"le taux monte"| G["7. Holdout<br/>--holdout --trials 3"]
    G -->|"ne généralise pas"| E
    G -->|"généralise"| H["8. Brief client<br/>client-brief-template.md"]
```

Commandes (depuis ce dossier, après `py basecamp_setup.py` à la racine du dépôt) :

```bash
uv run python Diagnose_Fix_Brief.py --trials 5                          # baseline
uv run python Diagnose_Fix_Brief.py --trials 5 --model claude-opus-4-8  # test « c'est le modèle ? »
uv run python Diagnose_Fix_Brief.py --ticket T-4471                     # une exécution, de bout en bout
uv run python Diagnose_Fix_Brief.py --holdout --trials 3                # généralisation
```

La méthode de raisonnement est dans `diagnostic-framework.md` : Symptôme, Hypothèses (au moins trois, avant d'ouvrir les fichiers), Preuves (citer la ligne exacte), Recommandation (fichier, ligne, changement, échec évité).

## 8. Règles du jeu

- **Autorisé** : prompts et outils (`system-prompt-*.txt`, `*-tools.json`), et tester d'autres modèles avec `--model` pour comparer qualité et coût.
- **Interdit comme correctif** : livrer un modèle plus gros ; modifier les graders, tickets ou la logique de score dans `Diagnose_Fix_Brief.py`.
- **Livrable final** : le brief client d'une page (cause, correctif, preuve avant/après avec le coût, réponse à « pourquoi pas un meilleur modèle ? »).
- Le dossier propose deux rôles (`path-cards.md`) : technique (corriger et mesurer, avec en bonus de réduire le coût) et commercial (raconter le diagnostic à Priya).

## 9. Où vous en êtes dans `runs.jsonl`

Trois runs enregistrés sur T-4471, tous à **0/5 RESOLVED** :

| Run | Modèle | RESOLVED | Coût / essai |
|---|---|---|---|
| 15:27 | claude-sonnet-5 | 0/5 | 0,127 $ |
| 15:30 | claude-opus-4-8 | 0/5 | 0,247 $ |
| 15:32 | claude-sonnet-5 | 0/5 | 0,127 $ |

Le modèle deux fois plus cher ne change pas le taux de résolution (sur 5 essais, ce qui reste un petit échantillon). Vous avez donc déjà de quoi répondre à la première moitié de la question de Priya. Il reste à comprendre pourquoi, en lisant une exécution (`--ticket T-4471`) puis les fichiers du coordinateur.
