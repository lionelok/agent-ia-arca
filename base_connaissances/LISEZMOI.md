# Base de connaissances — Agent Fiscal RDC

Déposez ici les **PDF officiels** qui nourrissent l'agent. Chaque PDF placé dans un
sous-dossier numéroté est indexé automatiquement (bouton « Recharger la base » dans
l'onglet *Base de connaissances*, ou redémarrage du serveur).

| Dossier | Contenu attendu |
|---|---|
| `01_textes_legaux/` | Code des impôts, lois de finances annuelles, ordonnances-lois, décrets |
| `02_regimes_fiscaux/` | Textes sur la classification des contribuables (grandes, moyennes, petites et micro-entreprises), impôt synthétique, seuils de chiffre d'affaires, centres de rattachement (DGE, CDI, CIS) |
| `03_tva/` | Ordonnance-loi instituant la TVA et ses modifications, taux, exonérations, régimes de remboursement |
| `04_factures_normalisees/` | Arrêtés / décisions sur la facture normalisée et le Dispositif Électronique Fiscal (DEF, MCF, SFE), spécifications techniques, modèles de factures, calendrier de déploiement, sanctions |
| `05_procedures_formulaires/` | Guides de déclaration, formulaires, calendrier fiscal, procédures e-Tax / télédéclaration |
| `06_circulaires_notes_faq/` | Circulaires, notes de service, communiqués et FAQ de la DGI |
| `_modeles/` | **Non indexé.** Modèles et fiches de travail |

## Bonnes pratiques
1. **Source** : télécharger depuis https://dgi.gouv.cd/ (rubriques textes légaux, communiqués, facture normalisée) ou le Journal officiel.
2. **Nommage** : `AAAA-MM-JJ_type_objet.pdf`, ex. `2024-01-01_arrete_facture-normalisee.pdf`, `2025_loi-de-finances.pdf`. La date permet à l'agent de privilégier le texte le plus récent.
3. **PDF texte** plutôt que scans : l'onglet *Base* signale les scans (« scan »). Ils restent lisibles par l'agent en mode *complet*, mais pas en mode *recherche*. Passez-les à l'OCR si possible.
4. **Un sujet par fichier**, pas de doublons ni de versions abrogées (déplacez-les dans `_archives/`, non indexé).
5. **Taille** : jusqu'à ~20 Mo / ~450 pages au total, toute la base est lue à chaque question (mode *complet*, mis en cache). Au-delà, l'agent passe en mode *recherche* (pages les plus pertinentes). Seuils réglables via `KB_MAX_FULL_MB` et `KB_MAX_FULL_PAGES`.
6. **Notes internes** : vos propres synthèses validées peuvent être ajoutées en PDF dans `06_circulaires_notes_faq/` (partez du modèle `_modeles/fiche_synthese_modele.pdf`).
