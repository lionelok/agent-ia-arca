-- Assistant ARCA : tables Supabase (à exécuter une fois dans Supabase → SQL Editor).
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

-- 4. Vérification des attestations par QR code, mode test :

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

-- 5. Fiches Markdown de la base de connaissances (onglet Base de connaissances) :

create table if not exists public.base_markdown (
  chemin text primary key check (chemin ~ '^[0-9A-Za-z][0-9A-Za-z_-]{0,63}/[A-Za-z0-9][A-Za-z0-9._ -]{0,120}\.(md|markdown)$'),
  contenu text not null check (length(contenu) between 1 and 1000000),
  updated_at timestamptz not null default now(),
  updated_by uuid references auth.users (id) on delete set null
);
alter table public.base_markdown enable row level security;  -- aucune policy : accès serveur uniquement
