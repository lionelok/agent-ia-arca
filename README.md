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
- **Utilisateurs** : créer un compte (e-mail et mot de passe temporaire), changer le rôle (utilisateur / administrateur),
  réinitialiser un mot de passe, supprimer un compte. Un administrateur ne peut ni se retirer ses droits ni supprimer son propre compte.
- **Paramètres de l'agent** : modèle OpenAI, niveaux d'effort, recherche sur dgi.gouv.cd, instructions de l'agent et règles
  de facture (JSON). Enregistrés dans Supabase, ils remplacent les valeurs par défaut (variables d'environnement,
  `app/prompts.py`, `config/regles_facture.json`) et s'appliquent sous 30 s.

Mise en place :
1. Dans Supabase → **SQL Editor**, exécuter `supabase/schema.sql` (tables `profiles` et `agent_settings`).
2. Dans **Authentication → Sign In / Providers**, désactiver *Allow new users to sign up* : seuls les administrateurs créent les comptes.
3. Créer le premier compte dans **Authentication → Users → Add user**, puis exécuter
   `update public.profiles set role = 'admin' where email = '…';`
4. Renseigner `SUPABASE_URL`, `SUPABASE_ANON_KEY` et `SUPABASE_SERVICE_ROLE_KEY` dans `.env` et sur Vercel
   (Settings → Environment Variables), puis redéployer. Sans ces variables, le site refuse tout accès.

## Vérification par QR code (simulation)

En attendant l'API de vérification de la DGI, l'onglet *Vérifier une facture* accepte une photo du QR code et la
compare au registre local `factures_certifiees/references.json` (non versionné ; à créer en copiant `references.exemple.json`) : QR connu → **CERTIFIÉE** (avec l'image de la facture
si elle est renseignée), sinon **NON TROUVÉE**. Pour ajouter une facture : déposer l'image de son QR code (et, si
souhaité, l'image de la facture) dans `factures_certifiees/`, puis ajouter une entrée dans `references.json`
(modèle : `EX-2026-0001`). Le registre est relu à chaque vérification. À remplacer par l'API DGI dans `app/qr.py`.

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
