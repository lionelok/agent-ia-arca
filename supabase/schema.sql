-- Agent Fiscal RDC : tables Supabase (à exécuter une fois dans Supabase → SQL Editor).
-- Le serveur y accède avec la clé service_role ; le navigateur ne lit rien directement.

-- 1. Profils : rôle de chaque compte ('user' ou 'admin').
create table if not exists public.profiles (
  id uuid primary key references auth.users (id) on delete cascade,
  email text,
  role text not null default 'user' check (role in ('user', 'admin')),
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
