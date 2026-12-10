-- Assistant ARCA : migration 004 (à exécuter une fois dans Supabase → SQL Editor). Peut être relancée sans risque.
-- Table des attestations de référence pour le mode « test » de la vérification par QR code.
-- Le QR code scanné donne un numéro de référence : s'il existe dans cette table, l'attestation est déclarée authentique
-- (puis « expirée » si date_fin est passée). Gérez-les dans l'onglet Administration → Attestations de test.

create table if not exists public.attestations_reference (
  reference text primary key check (reference ~ '^[A-Za-z0-9][A-Za-z0-9./_-]{2,63}$'),
  numero_contrat text,
  assureur text,
  numero_agrement text,     -- agrément ARCA de l'assureur, ex. 12001
  souscripteur text,
  branche text,             -- ex. RC automobile
  immatriculation text,
  date_debut date,
  date_fin date,
  image_url text,           -- facultatif : lien https vers l'image du certificat
  created_at timestamptz not null default now(),
  check (date_debut is null or date_fin is null or date_debut <= date_fin)
);
alter table public.attestations_reference enable row level security;  -- aucune policy : lecture par le serveur uniquement

-- Attestation d'exemple : son QR code est exemples/qr_attestation_test.png
insert into public.attestations_reference (reference, numero_contrat, assureur, numero_agrement, souscripteur, branche,
                                           immatriculation, date_debut, date_fin)
values ('EX-RC-2026-0001', 'POL-AUTO-2026-0001', 'Assureur Exemple SA', '00000', 'Souscripteur Exemple', 'RC automobile',
        'TEST-0001', '2026-01-01', '2030-12-31')
on conflict (reference) do nothing;
