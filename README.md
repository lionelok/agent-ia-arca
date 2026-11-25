# Agent Fiscal RDC

Application web avec un agent IA (OpenAI) qui :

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
cp .env.example .env   # puis renseigner OPENAI_API_KEY
```

```bash
uvicorn app.main:app --reload --env-file .env
```

Ouvrir http://localhost:8000.

## Nourrir l'agent

Déposez les PDF officiels de la DGI (https://dgi.gouv.cd/) dans `base_connaissances/` (voir
`base_connaissances/LISEZMOI.md` pour le classement), puis cliquez sur **Recharger la base** dans l'onglet
*Base de connaissances*. Aucun réentraînement : les documents sont lus par le modèle à chaque requête
(préfixe mis en cache automatiquement par OpenAI), et les réponses citent leurs sources dans le texte (document, page).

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
tests/                Tests hors ligne (client OpenAI simulé) : python -m pytest tests
```

## Comptes et administration (Supabase)

Il faut un compte pour utiliser le site. Les administrateurs ont en plus un onglet **Administration** :
- **Utilisateurs** : deux profils, **Public** (accès à l'assistant) et **Administrateur**. Créer un compte (e-mail et
  mot de passe temporaire), changer le rôle, réinitialiser un mot de passe, **bloquer** un compte 24 h, 7 jours ou 30 jours,
  le **bannir** définitivement ou le **débloquer**, supprimer un compte. Un compte bloqué ne peut plus se connecter et ses
  sessions ouvertes sont refusées immédiatement. Un administrateur ne peut ni se retirer ses droits, ni se bloquer, ni
  supprimer son propre compte.
- **Paramètres de l'agent** : modèle OpenAI, niveaux d'effort, recherche sur dgi.gouv.cd, instructions de l'agent et règles
  de facture (JSON). Enregistrés dans Supabase, ils remplacent les valeurs par défaut (variables d'environnement,
  `app/prompts.py`, `config/regles_facture.json`) et s'appliquent sous 30 s.

Mise en place :
1. Dans Supabase → **SQL Editor**, exécuter `supabase/schema.sql` (tables `profiles` et `agent_settings`).
   Projet installé avant l'ajout du blocage : exécuter aussi `supabase/migration_002_public_blocage.sql`.
2. Dans **Authentication → Sign In / Providers**, désactiver *Allow new users to sign up* : seuls les administrateurs créent les comptes.
3. Créer le premier compte dans **Authentication → Users → Add user**, puis exécuter
   `update public.profiles set role = 'admin' where email = '…';`
4. Renseigner `SUPABASE_URL`, `SUPABASE_ANON_KEY` et `SUPABASE_SERVICE_ROLE_KEY` dans `.env` et sur Vercel
   (Settings → Environment Variables), puis redéployer. Sans ces variables, le site refuse tout accès.

## Vérification des factures par QR code

Onglet **Vérifier une facture** : « Scanner le QR code » ouvre l'appareil photo du téléphone (ou choisir / déposer une image).
Le QR code est lu, son **numéro de référence** est extrait, puis recherché :

| Mode (onglet Administration) | Où est cherchée la référence |
|---|---|
| **Test** (par défaut) | Table Supabase `factures_reference` : exécuter `supabase/migration_003_factures_reference.sql`, puis gérer les factures de test dans l'onglet **Administration → Factures de test** (ajout, suppression, téléchargement du QR code à scanner) ou dans *Table Editor*. Une facture d'exemple est fournie (QR : `exemples/qr_facture_test.png`). |
| **Live** | API de vérification : `VERIFICATION_API_URL` (avec `{reference}`, ex. `https://api.exemple.cd/factures/{reference}`) et `VERIFICATION_API_KEY` (envoyée en `Authorization: Bearer`). Réponse supposée : 200 + JSON = trouvée, 404 = inconnue ; à ajuster dans `app/qr.py` (`_verifier_api`) quand la spécification sera fournie. |

Extraction de la référence : expression régulière réglable dans Administration (groupe nommé `ref`). Par défaut elle
reconnaît `REF:`, `référence=`, `FACT:`, `numéro:`, `code=`, les paramètres d'URL (`?ref=…`) et un QR qui ne contient
que la référence. Résultats possibles : facture vérifiée, référence inconnue, QR illisible, référence absente, vérification indisponible.

## Configuration (variables d'environnement)

| Variable | Défaut | Rôle |
|---|---|---|
| `OPENAI_MODEL` | `gpt-5` | Modèle utilisé (doit accepter les PDF et le raisonnement) |
| `EFFORT_CHAT` / `EFFORT_FACTURE` | `medium` / `high` | Effort de raisonnement (`low` / `medium` / `high`) |
| `KB_MAX_FULL_MB` / `KB_MAX_FULL_PAGES` | `20` / `450` | Au-delà, passage en mode recherche |
| `KB_TOP_PAGES` | `25` | Pages envoyées en mode recherche |

## Avertissement

Les valeurs par défaut de `config/regles_facture.json` (taux 16 / 8 / 0 %, liste des mentions) sont à
confirmer avec les textes DGI en vigueur. L'agent ne remplace pas l'avis de la DGI ou d'un conseiller fiscal agréé.
