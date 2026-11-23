-- Agent Fiscal RDC : migration 003 (à exécuter une fois dans Supabase → SQL Editor). Peut être relancée sans risque.
-- Table des factures de référence pour le mode « test » de la vérification par QR code.
-- Le QR code scanné donne un numéro de référence : s'il existe dans cette table, la facture est déclarée vérifiée.
-- Ajoutez vos factures de test ici (Table Editor → factures_reference → Insert row).

create table if not exists public.factures_reference (
  reference text primary key check (reference ~ '^[A-Za-z0-9][A-Za-z0-9./_-]{2,63}$'),
  numero_facture text,
  emetteur text,
  nif_emetteur text,
  client text,
  date_emission date,
  total_ttc numeric,
  devise text,
  code_def text,
  image_url text,           -- facultatif : lien https vers l'image de la facture
  created_at timestamptz not null default now()
);
alter table public.factures_reference enable row level security;  -- aucune policy : lecture par le serveur uniquement

-- Facture d'exemple : son QR code est exemples/qr_facture_test.png
insert into public.factures_reference (reference, numero_facture, emetteur, nif_emetteur, client, date_emission, total_ttc, devise, code_def)
values ('EX-2026-0001', 'EX-2026-0001', 'Société Exemple SARL', 'A0000000T', 'Client Exemple', '2026-11-01', 1160000, 'CDF', 'TEST-DEF-0001')
on conflict (reference) do nothing;
