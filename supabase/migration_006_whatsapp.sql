-- Assistant ARCA : migration 006 (à exécuter une fois dans Supabase → SQL Editor). Peut être relancée sans risque.
-- Conversations WhatsApp : contexte des réponses, quota journalier par numéro, dédoublonnage des notifications Meta.
-- Données personnelles (numéros, questions) : purger selon la durée de conservation retenue, ex.
--   delete from public.whatsapp_messages where created_at < now() - interval '90 days';

create table if not exists public.whatsapp_messages (
  id bigint generated always as identity primary key,
  numero text not null check (numero ~ '^[0-9]{6,20}$'),
  role text not null check (role in ('user', 'assistant')),
  contenu text not null,
  message_id text unique,  -- identifiant Meta (wamid) des messages reçus
  created_at timestamptz not null default now()
);
create index if not exists whatsapp_messages_numero_id on public.whatsapp_messages (numero, id desc);
alter table public.whatsapp_messages enable row level security;  -- aucune policy : accès serveur uniquement
