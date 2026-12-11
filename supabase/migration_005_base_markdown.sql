-- Assistant ARCA : migration 005 (à exécuter une fois dans Supabase → SQL Editor). Peut être relancée sans risque.
-- Fiches Markdown (.md) de la base de connaissances, chargées depuis l'onglet « Base de connaissances ».
-- chemin = <sous-dossier de base_connaissances>/<nom>.md ; une fiche du même chemin remplace l'ancienne.

create table if not exists public.base_markdown (
  chemin text primary key check (chemin ~ '^[0-9A-Za-z][0-9A-Za-z_-]{0,63}/[A-Za-z0-9][A-Za-z0-9._ -]{0,120}\.(md|markdown)$'),
  contenu text not null check (length(contenu) between 1 and 1000000),
  updated_at timestamptz not null default now(),
  updated_by uuid references auth.users (id) on delete set null
);
alter table public.base_markdown enable row level security;  -- aucune policy : accès serveur uniquement
