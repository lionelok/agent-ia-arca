# Base de connaissances — Assistant ARCA

Déposez ici les **PDF officiels** qui nourrissent l'agent. Chaque PDF placé dans un
sous-dossier numéroté est indexé automatiquement (bouton « Recharger la base » dans
l'onglet *Base de connaissances*, ou redémarrage du serveur).

Les textes publiés sur https://arca.cd/ (rubrique *Réglementation*) ont été chargés le 2026-12-10.

| Dossier | Contenu attendu |
|---|---|
| `01_code_des_assurances/` | Loi n° 15/005 du 17 mars 2015 portant Code des assurances, ses modifications, registre des textes d'application |
| `02_decrets_arretes/` | Décrets et arrêtés (ministériels, interministériels) : assurances obligatoires, garanties minimales, barèmes d'indemnisation, contribution de surveillance |
| `03_reglements_arca/` | Règlements de l'ARCA : agrément, certificat d'assurance, tarifs minima, courtage, carte professionnelle, bancassurance |
| `04_circulaires_arca/` | Circulaires de l'ARCA (un « projet » de circulaire n'a pas force obligatoire : l'agent le signale) |
| `05_operateurs_agrees/` | Listes des sociétés d'assurances, réassureurs et intermédiaires agréés (générée par `scripts/generer_modeles.py`) |
| `06_guides_communiques_faq/` | Communiqués, guides (assurance à l'importation…), FAQ, rapports annuels sur le marché, fiches de synthèse validées |
| `_modeles/` | **Non indexé.** Modèles et fiches de travail |

## Bonnes pratiques
1. **Source** : télécharger depuis https://arca.cd/ (rubriques Réglementation, Opérateurs, Publications) ou le Journal officiel.
2. **Nommage** : `AAAA-MM-JJ_type_objet.pdf`, ex. `2021-11-19_reglement-002-21_tarif-minimum-rc-auto.pdf`. La date permet à l'agent de privilégier le texte le plus récent.
3. **PDF texte** plutôt que scans : l'onglet *Base* signale les scans (« scan »). Ils restent lisibles par l'agent en mode *complet*, mais pas en mode *recherche*. Passez-les à l'OCR si possible.
4. **Un sujet par fichier**, pas de doublons ni de versions abrogées (déplacez-les dans `_archives/`, non indexé).
5. **Taille** : jusqu'à ~20 Mo / ~450 pages au total, toute la base est lue à chaque question (mode *complet*, mis en cache). Au-delà, l'agent passe en mode *recherche* (pages les plus pertinentes). Seuils réglables via `KB_MAX_FULL_MB` et `KB_MAX_FULL_PAGES`. La base livrée fait environ 16 Mo et 380 pages : au-delà de quelques Mo de PDF supplémentaires, elle passera en mode *recherche*.
6. **Listes des agréés** : quand l'ARCA les met à jour, modifiez `config/regles_attestation.json` (ou l'onglet Administration), puis relancez `python scripts/generer_modeles.py` pour régénérer le PDF de `05_operateurs_agrees/`.
7. **Notes internes** : vos propres synthèses validées peuvent être ajoutées en PDF dans `06_guides_communiques_faq/` (partez du modèle `_modeles/fiche_synthese_modele.pdf`).
