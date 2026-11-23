-- Agent Fiscal RDC : migration 002 (à exécuter une fois dans Supabase → SQL Editor, sur un projet déjà installé).
-- 1. Le rôle 'user' devient 'public' : deux profils seulement, 'public' et 'admin'.
-- 2. Nouvelle colonne banned_until : fin du blocage ou du bannissement d'un compte.
-- Le script peut être relancé sans risque.

alter table public.profiles drop constraint if exists profiles_role_check;
update public.profiles set role = 'public' where role is distinct from 'admin';
alter table public.profiles alter column role set default 'public';
alter table public.profiles add constraint profiles_role_check check (role in ('public', 'admin'));

alter table public.profiles add column if not exists banned_until timestamptz;
