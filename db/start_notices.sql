create table dirtline_private.start_notice_recipient (
  singleton boolean primary key default true check(singleton),
  uid bigint not null
);

create table dirtline_private.bot_starts (
  uid bigint primary key,
  username text,
  first_start timestamptz not null default now(),
  sent_at timestamptz,
  leased_until timestamptz
);

-- Accounts already using the wallet are existing players.
insert into dirtline_private.bot_starts(uid,sent_at)
select uid, now() from dirtline_private.wallet on conflict do nothing;

create function public.dirtline_start_notice(api_secret text, action text, account bigint default null,
  handle text default null, is_owner boolean default false)
returns jsonb language plpgsql security definer set search_path = ''
as $$
declare
  recipient bigint;
  notice dirtline_private.bot_starts%rowtype;
begin
  if not exists (
    select 1 from dirtline_private.config
    where key = 'api' and digest = pg_catalog.sha256(pg_catalog.convert_to(api_secret, 'UTF8'))
  ) then raise exception 'Forbidden' using errcode = '42501'; end if;

  if action = 'register' and account > 0 then
    if is_owner then
      insert into dirtline_private.start_notice_recipient(uid) values(account) on conflict do nothing;
    end if;
    insert into dirtline_private.bot_starts(uid, username, sent_at)
      values(account, handle, case when is_owner then now() end) on conflict do nothing;
  elsif action = 'take' then
    select uid into recipient from dirtline_private.start_notice_recipient;
    if recipient is null then return null; end if;
    select * into notice from dirtline_private.bot_starts
      where sent_at is null and uid <> recipient and (leased_until is null or leased_until <= now())
      order by first_start for update skip locked limit 1;
    if not found then return null; end if;
    update dirtline_private.bot_starts set leased_until=now()+interval '60 seconds'
      where uid=notice.uid;
    return jsonb_build_object('recipient',recipient,'uid',notice.uid,'username',notice.username);
  elsif action = 'sent' then
    update dirtline_private.bot_starts set sent_at=now(), leased_until=null where uid=account;
  end if;
  return null;
end;
$$;
revoke all on function public.dirtline_start_notice(text,text,bigint,text,boolean) from public;
grant execute on function public.dirtline_start_notice(text,text,bigint,text,boolean) to anon;
