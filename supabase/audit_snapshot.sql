-- ============================================================
-- Audit > Compliance snapshot: product-wise compliance audit results.
-- Run in Supabase: SQL Editor -> New query -> paste -> Run (after schema.sql).
-- Safe to re-run. Holds NO data: results are imported from the app
-- (Audit > Compliance snapshot > Import), so nothing sensitive lives in git.
-- Access: admin users only (enforced by RLS, not just hidden in the UI).
-- ============================================================

create or replace function is_admin_user() returns boolean
language sql stable security definer set search_path = public as $$
  select exists (select 1 from profiles where id = auth.uid() and role = 'admin');
$$;

create table if not exists audit_snapshots (
  product           text primary key,                -- 'Insurance', 'Mutual Funds', ...
  entity            text,
  as_of             date,
  regulatory_basis  text,
  sources           jsonb not null default '[]'::jsonb,
  stats             jsonb not null default '{}'::jsonb,
  updated_by        uuid references profiles(id),
  updated_at        timestamptz not null default now()
);

create table if not exists audit_checks (
  id           uuid primary key default gen_random_uuid(),
  product      text not null references audit_snapshots(product) on delete cascade,
  section      text not null,
  check_id     text not null,
  requirement  text not null,
  reference    text,
  status       text not null default 'Not verified'
               check (status in ('Compliant','Partially compliant','Non-compliant','Not verified','Not applicable')),
  risk         text not null default 'Medium' check (risk in ('High','Medium','Low')),
  finding      text,
  evidence     text,
  data_needed  text,
  owner        text,
  notes        text,
  sort_order   int not null default 0,
  updated_by   uuid references profiles(id),
  updated_at   timestamptz not null default now(),
  unique (product, check_id)
);

create index if not exists idx_audit_checks_product on audit_checks(product);

alter table audit_snapshots enable row level security;
alter table audit_checks    enable row level security;

drop policy if exists "audit_snapshots_admin" on audit_snapshots;
create policy "audit_snapshots_admin" on audit_snapshots for all to authenticated
  using (is_admin_user()) with check (is_admin_user());

drop policy if exists "audit_checks_admin" on audit_checks;
create policy "audit_checks_admin" on audit_checks for all to authenticated
  using (is_admin_user()) with check (is_admin_user());

-- Newer Supabase projects don't grant table access to API roles by default.
-- RLS above still limits every row to admins.
grant select, insert, update, delete on public.audit_snapshots, public.audit_checks to authenticated;
grant execute on function public.is_admin_user() to authenticated;
