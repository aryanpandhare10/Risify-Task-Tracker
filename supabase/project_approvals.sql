-- ============================================================
-- Dashboard > Project overview: approval screenshots for completed projects.
-- Run in Supabase: SQL Editor -> New query -> paste -> Run. Safe to re-run.
-- Files live in the private "project-approvals" Storage bucket (images only,
-- 10 MB each); one project_approvals row per file.
-- Access (enforced by RLS):
--   view   - any signed-in user
--   upload - admins and the project's owner (lead), only while the project is completed
--   delete - admins and whoever uploaded the file
-- ============================================================

create table if not exists project_approvals (
  id            uuid primary key default gen_random_uuid(),
  project_id    uuid not null references projects(id) on delete cascade,
  file_name     text not null,
  storage_path  text not null unique,
  content_type  text,
  size_bytes    bigint,
  uploaded_by   uuid references profiles(id),
  created_at    timestamptz not null default now()
);
create index if not exists idx_project_approvals_project on project_approvals(project_id);

-- Can the signed-in user add approvals to this project?
create or replace function can_add_project_approval(p_project uuid) returns boolean
language sql stable security definer set search_path = public as $$
  select exists (
    select 1 from projects p
    where p.id = p_project and p.status = 'completed'
      and (is_admin_user() or p.lead_id = auth.uid())
  );
$$;

alter table project_approvals enable row level security;

drop policy if exists "project_approvals_select" on project_approvals;
create policy "project_approvals_select" on project_approvals for select to authenticated using (true);

drop policy if exists "project_approvals_insert" on project_approvals;
create policy "project_approvals_insert" on project_approvals for insert to authenticated
  with check (uploaded_by = auth.uid() and can_add_project_approval(project_id));

drop policy if exists "project_approvals_delete" on project_approvals;
create policy "project_approvals_delete" on project_approvals for delete to authenticated
  using (is_admin_user() or uploaded_by = auth.uid());

grant select, insert, delete on public.project_approvals to authenticated;
grant execute on function public.can_add_project_approval(uuid) to authenticated;

-- Storage: object keys are "<project_id>/<random>.<ext>".
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('project-approvals', 'project-approvals', false, 10485760,
        array['image/png', 'image/jpeg', 'image/webp', 'image/gif'])
on conflict (id) do update set public = false, file_size_limit = excluded.file_size_limit,
  allowed_mime_types = excluded.allowed_mime_types;

drop policy if exists "project_approvals_obj_select" on storage.objects;
create policy "project_approvals_obj_select" on storage.objects for select to authenticated
  using (bucket_id = 'project-approvals');

drop policy if exists "project_approvals_obj_insert" on storage.objects;
create policy "project_approvals_obj_insert" on storage.objects for insert to authenticated
  with check (bucket_id = 'project-approvals'
              and can_add_project_approval(((storage.foldername(name))[1])::uuid));

drop policy if exists "project_approvals_obj_delete" on storage.objects;
create policy "project_approvals_obj_delete" on storage.objects for delete to authenticated
  using (bucket_id = 'project-approvals'
         and (is_admin_user() or owner_id = auth.uid()::text));
