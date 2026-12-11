create table dirtline_private.grants (
  grant_id text primary key,
  username text not null,
  coins integer not null check (coins > 0),
  claimed_by bigint,
  claimed_at timestamptz
);

create function public.dirtline_claim_grants(api_secret text, account bigint, handle text)
returns bigint
language plpgsql security definer set search_path = ''
as $$
declare
  reward bigint;
begin
  if not exists (
    select 1 from dirtline_private.config
    where key = 'api' and digest = pg_catalog.sha256(pg_catalog.convert_to(api_secret, 'UTF8'))
  ) then
    raise exception 'Forbidden' using errcode = '42501';
  end if;
  if account is null or account <= 0 or handle is null then return 0; end if;
  with claimed as (
    update dirtline_private.grants
    set claimed_by = account, claimed_at = now()
    where username = lower(handle) and claimed_by is null
    returning coins
  )
  select coalesce(sum(coins), 0) into reward from claimed;
  if reward > 0 then
    insert into dirtline_private.wallet(uid, credits) values(account, reward)
    on conflict (uid) do update set credits = dirtline_private.wallet.credits + excluded.credits;
  end if;
  return reward;
end;
$$;
revoke all on function public.dirtline_claim_grants(text,bigint,text) from public;
grant execute on function public.dirtline_claim_grants(text,bigint,text) to anon;
