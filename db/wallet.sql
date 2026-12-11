create schema if not exists dirtline_private;

create table dirtline_private.config (key text primary key, digest bytea not null);
create table dirtline_private.wallet (
  uid bigint primary key,
  credits bigint not null default 0,
  views integer not null default 0 check (views between 0 and 2),
  pending_until timestamptz,
  next_ad timestamptz
);
create table dirtline_private.payments (
  charge text primary key,
  invoice text not null,
  uid bigint not null,
  stars integer not null,
  coins integer not null,
  received_at timestamptz not null default now()
);

create function public.dirtline_wallet(
  api_secret text, action text, account bigint,
  charge_id text default null, invoice_id text default null,
  star_amount integer default null, coin_amount integer default null
) returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare
  w dirtline_private.wallet%rowtype;
begin
  if not exists (
    select 1 from dirtline_private.config
    where key = 'api' and digest = pg_catalog.sha256(pg_catalog.convert_to(api_secret, 'UTF8'))
  ) then
    raise exception 'Forbidden' using errcode = '42501';
  end if;
  if account is null or account <= 0 then raise exception 'Invalid account'; end if;

  insert into dirtline_private.wallet(uid) values(account) on conflict do nothing;
  select * into w from dirtline_private.wallet where uid = account for update;

  if action = 'payment' then
    if charge_id is null or invoice_id is null or star_amount <= 0 or coin_amount <= 0 then
      raise exception 'Invalid payment';
    end if;
    insert into dirtline_private.payments(charge, invoice, uid, stars, coins)
      values(charge_id, invoice_id, account, star_amount, coin_amount) on conflict do nothing;
    if found then
      update dirtline_private.wallet set credits = credits + coin_amount
        where uid = account returning * into w;
    end if;
  elsif action = 'ad_start' then
    if w.pending_until > now() or w.next_ad > now() then
      return jsonb_build_object('credits', w.credits, 'views', w.views, 'started', false);
    end if;
    update dirtline_private.wallet set pending_until = now() + interval '4 minutes'
      where uid = account returning * into w;
  elsif action = 'ad_cancel' then
    update dirtline_private.wallet set pending_until = null, next_ad = now() + interval '7 seconds'
      where uid = account and pending_until is not null returning * into w;
    if not found then select * into w from dirtline_private.wallet where uid = account; end if;
  elsif action = 'ad_confirm' then
    if w.pending_until > now() then
      update dirtline_private.wallet
        set pending_until = null, next_ad = now() + interval '7 seconds',
            credits = credits + case when views = 2 then 30000 else 0 end,
            views = (views + 1) % 3
        where uid = account returning * into w;
    end if;
  elsif action <> 'state' then
    raise exception 'Unknown action';
  end if;
  return jsonb_build_object('credits', w.credits, 'views', w.views, 'started', action = 'ad_start',
    'pending', coalesce(w.pending_until > now(), false));
end;
$$;
revoke all on function public.dirtline_wallet(text,text,bigint,text,text,integer,integer) from public;
grant execute on function public.dirtline_wallet(text,text,bigint,text,text,integer,integer) to anon;
