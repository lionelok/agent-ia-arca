# Agent Fiscal RDC

Application web avec un agent IA (Claude) qui :

1. **conseille sur le régime fiscal** en RDC (classification de l'entreprise, impôts, déclarations, échéances) ;
2. **répond aux questions TVA / facture normalisée** en citant les PDF de la base de connaissances ;
3. **vérifie les factures normalisées** (PDF ou photo) : extraction des données, mentions obligatoires,
   éléments DEF/MCF (code, QR code, compteur), recalcul des montants HT / TVA / TTC, verdict et recommandations.

## Démarrage

```bash
cd agent-fiscal-rdc
```

```bash
pip install -r requirements.txt
```

```bash
export ANTHROPIC_API_KEY=sk-ant-...
```

```bash
uvicorn app.main:app --reload
```

Ouvrir http://localhost:8000.

## Nourrir l'agent

Déposez les PDF officiels de la DGI (https://dgi.gouv.cd/) dans `base_connaissances/` (voir
`base_connaissances/LISEZMOI.md` pour le classement), puis cliquez sur **Recharger la base** dans l'onglet
*Base de connaissances*. Aucun réentraînement : les documents sont lus par Claude à chaque requête
(mis en cache pour réduire le coût), et chaque réponse indique ses sources (document et page).

## Structure

```
app/main.py           API FastAPI : /api/chat (streaming), /api/verifier-facture, /api/base
app/knowledge.py      Indexation des PDF, modes « complet » (PDF entiers en cache) et « recherche » (pages pertinentes)
app/invoice.py        Schéma d'extraction des factures + contrôles déterministes
app/prompts.py        Instructions de l'agent (modifiables)
config/regles_facture.json   Mentions obligatoires, taux de TVA admis, devises, tolérance : à aligner sur les textes en vigueur
static/index.html     Interface web (assistant, vérification de facture, état de la base)
base_connaissances/   Dossier des PDF de connaissance
exemples/facture_test.pdf    Facture de test avec erreurs volontaires (pas de code DEF/QR, ligne 2 mal calculée)
scripts/generer_modeles.py   Régénère le modèle de fiche et la facture de test
```

## Configuration (variables d'environnement)

| Variable | Défaut | Rôle |
|---|---|---|
| `CLAUDE_MODEL` | `claude-opus-5-5` | Modèle utilisé |
| `EFFORT_CHAT` / `EFFORT_FACTURE` | `medium` / `high` | Effort de raisonnement (low → max) |
| `KB_MAX_FULL_MB` / `KB_MAX_FULL_PAGES` | `20` / `450` | Au-delà, passage en mode recherche |
| `KB_TOP_PAGES` | `25` | Pages envoyées en mode recherche |

Le repli automatique côté serveur (`fallbacks: "default"`) est activé : si le modèle décline une requête,
l'API la relance sur un modèle de repli.

## Avertissement

Les valeurs par défaut de `config/regles_facture.json` (taux 16 / 8 / 0 %, liste des mentions) sont à
confirmer avec les textes DGI en vigueur. L'agent ne remplace pas l'avis de la DGI ou d'un conseiller fiscal agréé.
