-- Apply only after review in the existing energy Supabase project.
-- TF issue slots are independent from the daily (day,page) edit key.
create table if not exists public.energy_tf_edits (
  slot text primary key check (slot ~ '^[0-9]{8}(05|08|14)$'),
  version bigint not null check (version > 0),
  payload jsonb not null check (jsonb_typeof(payload) = 'object' and payload->>'schema' = '1'),
  updated_at timestamptz not null default now()
);
alter table public.energy_tf_edits enable row level security;
revoke all on public.energy_tf_edits from public, anon, authenticated;
grant select on public.energy_tf_edits to authenticated;
create policy energy_tf_edits_read on public.energy_tf_edits for select to authenticated
using (exists (select 1 from public.energy_editors e where e.user_id=(select auth.uid()) and e.unlocked_at > now()-interval '24 hours'));

create schema if not exists energy_private;
revoke all on schema energy_private from public, anon, authenticated;
grant usage on schema energy_private to authenticated;

create or replace function energy_private.tf_save(p_slot text,p_expected_version bigint,p_payload jsonb)
returns jsonb language plpgsql security definer set search_path='' as $$
declare v_current bigint; v_saved public.energy_tf_edits%rowtype; v_day date;
begin
  if auth.uid() is null or not exists (
    select 1 from public.energy_editors where user_id=auth.uid() and unlocked_at>now()-interval '24 hours'
  ) then raise sqlstate 'PT403' using message='edit_unlock_required'; end if;
  if p_slot is null or p_slot !~ '^[0-9]{8}(05|08|14)$' or
     p_expected_version is null or p_expected_version<0 or p_payload is null or
     jsonb_typeof(p_payload)<>'object' or p_payload->>'schema' is distinct from '1' or
     octet_length(p_payload::text)>524288 then
    raise sqlstate 'PT400' using message='invalid_edit_payload';
  end if;
  v_day:=to_date(left(p_slot,8),'YYYYMMDD');
  if to_char(v_day,'YYYYMMDD')<>left(p_slot,8) or
     v_day<(now() at time zone 'Asia/Seoul')::date-29 or v_day>(now() at time zone 'Asia/Seoul')::date or
     not ((extract(isodow from v_day)=1 and right(p_slot,2) in ('05','08')) or
          -- 금요일이 휴일이면 화~목요일 14시로 앞당겨 만든다.
          (extract(isodow from v_day) between 2 and 5 and right(p_slot,2)='14')) then
    raise sqlstate 'PT400' using message='invalid_tf_slot';
  end if;
  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended('energy-tf:'||p_slot,0));
  select version into v_current from public.energy_tf_edits where slot=p_slot;
  if coalesce(v_current,0)<>p_expected_version then raise sqlstate 'PT409' using message='edit_conflict';end if;
  insert into public.energy_tf_edits(slot,version,payload,updated_at) values(p_slot,coalesce(v_current,0)+1,p_payload,now())
    on conflict(slot) do update set version=excluded.version,payload=excluded.payload,updated_at=excluded.updated_at
    returning * into v_saved;
  return to_jsonb(v_saved);
end;
$$;
revoke all on function energy_private.tf_save(text,bigint,jsonb) from public,anon,authenticated;
grant execute on function energy_private.tf_save(text,bigint,jsonb) to authenticated;
create or replace function public.energy_tf_save_edit(p_slot text,p_expected_version bigint,p_payload jsonb)
returns jsonb language sql security invoker set search_path='' as $$
  select energy_private.tf_save(p_slot,p_expected_version,p_payload);
$$;
revoke all on function public.energy_tf_save_edit(text,bigint,jsonb) from public,anon,authenticated;
grant execute on function public.energy_tf_save_edit(text,bigint,jsonb) to authenticated;
