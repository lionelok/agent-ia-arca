-- Agent Fiscal RDC : tables Supabase (à exécuter une fois dans Supabase → SQL Editor).
-- Le serveur y accède avec la clé service_role ; le navigateur ne lit rien directement.

-- 1. Profils : rôle de chaque compte ('public' ou 'admin') et fin d'un éventuel blocage.
create table if not exists public.profiles (
  id uuid primary key references auth.users (id) on delete cascade,
  email text,
  role text not null default 'public' check (role in ('public', 'admin')),
  banned_until timestamptz,
  created_at timestamptz not null default now()
);
alter table public.profiles enable row level security;
-- Chacun peut lire son propre profil ; aucune écriture depuis le navigateur.
drop policy if exists "lecture de son profil" on public.profiles;
create policy "lecture de son profil" on public.profiles for select using (auth.uid() = id);

-- Profil créé automatiquement pour chaque nouveau compte (y compris ceux créés depuis le tableau de bord).
create or replace function public.handle_new_user()
returns trigger language plpgsql security definer set search_path = '' as $$
begin
  insert into public.profiles (id, email) values (new.id, new.email) on conflict (id) do nothing;
  return new;
end;
$$;
drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created after insert on auth.users
  for each row execute procedure public.handle_new_user();

-- Profils des comptes existant avant ce script.
insert into public.profiles (id, email) select id, email from auth.users on conflict (id) do nothing;

-- 2. Paramètres de l'agent : une seule ligne (id = 1), modifiée depuis l'onglet Administration.
create table if not exists public.agent_settings (
  id int primary key default 1 check (id = 1),
  settings jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now(),
  updated_by uuid references auth.users (id) on delete set null
);
alter table public.agent_settings enable row level security;  -- aucune policy : accès serveur uniquement
insert into public.agent_settings (id) values (1) on conflict (id) do nothing;

-- 3. Premier administrateur : créez le compte dans Authentication → Users → Add user,
--    puis remplacez l'adresse ci-dessous et exécutez cette ligne.
-- update public.profiles set role = 'admin' where email = 'votre.adresse@exemple.com';

-- 4. Vérification par QR code, mode test :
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
