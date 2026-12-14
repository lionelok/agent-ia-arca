# Assistant ARCA

Application web avec un agent IA (OpenAI) dédiée à la réglementation des assurances en République Démocratique du Congo,
fondée sur les textes de l'Autorité de Régulation et de Contrôle des Assurances (ARCA, https://arca.cd/). L'agent :

1. **répond aux questions des assurés et du grand public** : assurances obligatoires (RC automobile, marchandises à
   l'importation, incendie, construction, transporteurs), lecture d'un contrat, sinistres, indemnisation, réclamations ;
2. **accompagne les assureurs et intermédiaires** : agrément, tarifs minima, rémunération des courtiers, carte
   professionnelle, bancassurance, obligations envers l'ARCA ;
3. **vérifie les certificats et attestations d'assurance** (PDF ou photo) : mentions obligatoires du Règlement ARCA
   n° 002/19, période de couverture, agrément de l'assureur et de l'intermédiaire, verdict et recommandations ;
4. **vérifie une attestation par son QR code** (base de test, puis API de l'ARCA ou des assureurs).

Les réponses citent leurs sources (document, page) et peuvent consulter le site arca.cd.

## Démarrage

```bash
cd agent-ia-arca
```

```bash
pip install -r requirements.txt
```

```bash
cp .env.example .env   # puis renseigner OPENAI_API_KEY et les clés Supabase
```

```bash
uvicorn app.main:app --reload --env-file .env
```

Ouvrir http://localhost:8000.

## Nourrir l'agent

La base livrée contient les textes publiés sur arca.cd au 10 décembre 2026 : Code des assurances (Loi n° 15/005 du
17 mars 2015), registre des textes d'application, décrets, arrêtés, règlements et circulaires de l'ARCA, et la liste des
opérateurs agréés. Ajoutez vos PDF dans `base_connaissances/` (voir `base_connaissances/LISEZMOI.md` pour le classement),
puis cliquez sur **Recharger la base** dans l'onglet *Base de connaissances*. Aucun réentraînement : à chaque question,
les pages les plus pertinentes (25 par défaut) sont extraites et envoyées au modèle (mode *recherche*). Envoyer toute la
base (mode *complet*, ~217 000 tokens) prenait 35 à 40 s par réponse, contre 6 à 8 s en mode recherche avec l'effort `low`.

## Structure

```
app/main.py           API FastAPI : /api/chat (streaming), /api/verifier-attestation, /api/verifier-qr, /api/base
app/knowledge.py      Indexation des PDF, modes « complet » (PDF entiers en cache) et « recherche » (pages pertinentes)
app/attestation.py    Schéma d'extraction des certificats + contrôles déterministes (mentions, validité, agréments)
app/prompts.py        Instructions de l'agent (modifiables)
config/regles_attestation.json   Mentions obligatoires, listes des assureurs et intermédiaires agréés, devises
static/index.html     Interface web (assistant, vérification d'attestation, base de connaissances, administration)
base_connaissances/   Dossier des PDF de connaissance
exemples/attestation_test.pdf    Certificat de test avec erreurs volontaires (assureur non agréé, couverture expirée, châssis absent)
exemples/qr_attestation_test.png QR code de l'attestation d'exemple (mode test)
scripts/generer_modeles.py       Régénère la fiche de synthèse, la liste PDF des agréés, le certificat et le QR de test
tests/                Tests hors ligne (client OpenAI simulé) : python -m pytest tests
```

## Identité visuelle

Couleurs relevées sur arca.cd : bleu pétrole `#1b4962` et rose corail `#e94d65`, définies en tête de `static/index.html`
(variables `--arca` et `--accent`). Le symbole du bouclier est un emblème provisoire : remplacez-le par le logo officiel
de l'ARCA quand il est fourni (symbole `#mark` et favicon dans `static/index.html`).

## Comptes et administration (Supabase)

Il faut un compte pour utiliser le site. Les administrateurs ont en plus un onglet **Administration** :
- **Utilisateurs** : deux profils, **Public** (accès à l'assistant) et **Administrateur**. Créer un compte (e-mail et
  mot de passe temporaire), changer le rôle, réinitialiser un mot de passe, **bloquer** un compte 24 h, 7 jours ou 30 jours,
  le **bannir** définitivement ou le **débloquer**, supprimer un compte. Un compte bloqué ne peut plus se connecter et ses
  sessions ouvertes sont refusées immédiatement. Un administrateur ne peut ni se retirer ses droits, ni se bloquer, ni
  supprimer son propre compte.
- **Attestations de test** : références utilisées par la vérification QR en mode test.
- **Paramètres de l'agent** : modèle OpenAI, niveaux d'effort, recherche sur arca.cd, instructions de l'agent et règles de
  contrôle (JSON, dont les listes des opérateurs agréés). Enregistrés dans Supabase, ils remplacent les valeurs par défaut
  (variables d'environnement, `app/prompts.py`, `config/regles_attestation.json`) et s'appliquent sous 30 s.
  Des paramètres enregistrés par l'ancienne version fiscale de l'application sont ignorés.

Mise en place :
1. Dans Supabase → **SQL Editor**, exécuter `supabase/schema.sql` (tables `profiles`, `agent_settings` et `attestations_reference`).
   Projet installé avec l'ancienne version : exécuter `supabase/migration_002_public_blocage.sql` (si besoin) et
   `supabase/migration_004_attestations_reference.sql`.
2. Dans **Authentication → Sign In / Providers**, désactiver *Allow new users to sign up* : seuls les administrateurs créent les comptes.
3. Créer le premier compte dans **Authentication → Users → Add user**, puis exécuter
   `update public.profiles set role = 'admin' where email = '…';`
4. Renseigner `SUPABASE_URL`, `SUPABASE_ANON_KEY` et `SUPABASE_SERVICE_ROLE_KEY` dans `.env` et sur Vercel
   (Settings → Environment Variables), puis redéployer. Sans ces variables, le site refuse tout accès.

## Vérification des attestations

Onglet **Vérifier une attestation** :

- **QR code** : « Scanner le QR code » ouvre l'appareil photo du téléphone (ou choisir / déposer une image). Le QR code est
  lu, son **numéro de référence** est extrait, puis recherché. Résultats possibles : attestation valide, couverture expirée
  (date de fin passée), référence inconnue, QR illisible, référence absente, vérification indisponible.

  | Mode (onglet Administration) | Où est cherchée la référence |
  |---|---|
  | **Test** (par défaut) | Table Supabase `attestations_reference`, gérée dans **Administration → Attestations de test** (ajout, suppression, téléchargement du QR code à scanner). Une attestation d'exemple est fournie (QR : `exemples/qr_attestation_test.png`). |
  | **Live** | API de vérification : `VERIFICATION_API_URL` (avec `{reference}`, ex. `https://api.exemple.cd/attestations/{reference}`) et `VERIFICATION_API_KEY` (envoyée en `Authorization: Bearer`). Réponse supposée : 200 + JSON = trouvée (`date_fin` au format AAAA-MM-JJ pour le contrôle d'expiration), 404 = inconnue ; à ajuster dans `app/qr.py` (`_verifier_api`) quand la spécification sera fournie. |

  Extraction de la référence : expression régulière réglable dans Administration (groupe nommé `ref`). Par défaut elle
  reconnaît `REF:`, `CERT:`, `attestation:`, `police=`, `contrat:`, `numéro:`, `code=`, les paramètres d'URL
  (`?ref=…`, `?police=…`) et un QR qui ne contient que la référence.

- **Analyse du document** : l'IA lit un certificat, une vignette ou une police (PDF ou photo) et des contrôles automatiques
  vérifient les mentions obligatoires (Règlement ARCA n° 002/19, articles 1, 2 et 5 ; les mentions du véhicule ne sont
  exigées que pour l'assurance automobile), la période de couverture, la durée d'un certificat provisoire (un mois au plus)
  et l'agrément de l'assureur et de l'intermédiaire d'après les listes de `config/regles_attestation.json`.

## Configuration (variables d'environnement)

| Variable | Défaut | Rôle |
|---|---|---|
| `OPENAI_MODEL` | `gpt-5.5` | Modèle utilisé (doit accepter les PDF et le raisonnement) |
| `EFFORT_CHAT` / `EFFORT_ATTESTATION` | `low` / `high` | Effort de raisonnement (`low` / `medium` / `high`) |
| `KB_MAX_FULL_MB` / `KB_MAX_FULL_PAGES` | `2` / `60` | Au-delà, passage en mode recherche (pages pertinentes seulement) |
| `KB_TOP_PAGES` | `25` | Pages envoyées en mode recherche |

## Avertissement

Les listes des opérateurs agréés de `config/regles_attestation.json` ont été relevées sur arca.cd le 10 décembre 2026 :
tenez-les à jour. L'assistant donne une information indicative ; il ne remplace pas une décision de l'ARCA ni le conseil
d'un professionnel agréé.

## WhatsApp

Le même assistant répond sur WhatsApp (Meta Cloud API), via le webhook `/webhook/whatsapp` :

- message écrit → réponse de l'assistant (10 derniers messages repris comme contexte) ;
- photo contenant un QR code → vérification de la référence ; photo sans QR code → analysée avec la question ;
- PDF → contrôle complet de l'attestation.

Mise en place :
1. Supabase → SQL Editor : exécuter `supabase/migration_006_whatsapp.sql`.
2. Meta for Developers → application de type *Business* → produit WhatsApp : noter le *Phone number ID*, créer un jeton permanent (utilisateur système avec la permission `whatsapp_business_messaging`), noter le *App secret*.
3. Renseigner les variables `WHATSAPP_*` (voir `.env.example`).
4. WhatsApp → Configuration → Webhook : URL `https://<domaine>/webhook/whatsapp`, *Verify token* = `WHATSAPP_VERIFY_TOKEN`, puis s'abonner au champ `messages`.

En préproduction, limiter l'accès avec `WHATSAPP_NUMEROS_AUTORISES`. Les conversations (numéros et questions) sont des données personnelles : fixer une durée de conservation (exemple de purge dans la migration).
