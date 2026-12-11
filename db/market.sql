create table dirtline_private.market_catalog (
  model text primary key, price bigint not null, duplicate bigint not null, exclusive boolean not null
);
create table dirtline_private.market_garages (
  code text primary key, cost integer not null, odds jsonb not null
);
create table dirtline_private.market_players (
  uid bigint primary key, balance bigint not null default 25000 check(balance>=0), display_name text not null default 'Игрок', starter_given boolean not null default false
);
create table dirtline_private.market_bikes (
  id uuid primary key default gen_random_uuid(), owner bigint not null references dirtline_private.market_players(uid),
  model text not null references dirtline_private.market_catalog(model), acquired_at timestamptz not null default now()
);
create index market_bikes_owner on dirtline_private.market_bikes(owner);
create table dirtline_private.market_listings (
  id uuid primary key default gen_random_uuid(), bike uuid not null references dirtline_private.market_bikes(id),
  seller bigint not null references dirtline_private.market_players(uid), price bigint not null check(price between 1 and 1000000000),
  status text not null default 'open' check(status in ('open','sold','cancelled')), published timestamptz not null default now()
);
create unique index market_one_open_listing on dirtline_private.market_listings(bike) where status='open';
create table dirtline_private.market_trades (
  listing uuid primary key references dirtline_private.market_listings(id), bike uuid not null references dirtline_private.market_bikes(id),
  seller bigint not null, buyer bigint not null, price bigint not null, fee bigint not null,
  created_at timestamptz not null default now(), seen boolean not null default false
);
create table dirtline_private.market_requests (
  uid bigint not null, id uuid not null, result jsonb not null, primary key(uid,id)
);
alter table dirtline_private.race_sessions add column market_bike uuid references dirtline_private.market_bikes(id);

create function dirtline_private.market_add_wallet_credit() returns trigger
language plpgsql security definer set search_path='' as $$
declare delta bigint;
begin
  delta := new.credits - case when tg_op='UPDATE' then old.credits else 0 end;
  if delta>0 then
    insert into dirtline_private.market_players(uid,balance) values(new.uid,25000+delta)
      on conflict(uid) do update set balance=dirtline_private.market_players.balance+delta;
  end if;
  return new;
end;
$$;
create trigger market_credit after insert or update of credits on dirtline_private.wallet
for each row execute function dirtline_private.market_add_wallet_credit();

create function public.dirtline_market(
  api_secret text, account bigint, action text, nickname text default null,
  request_id uuid default null, subject text default null, asking bigint default null,
  instance uuid default null, filters jsonb default '{}'
) returns jsonb language plpgsql security definer set search_path='' as $$
declare
  item dirtline_private.market_bikes%rowtype;
  offer dirtline_private.market_listings%rowtype;
  model dirtline_private.market_catalog%rowtype;
  garage dirtline_private.market_garages%rowtype;
  balance_now bigint;
  take_home bigint;
  spin integer;
  options_count integer;
  reward_model text;
  duplicate bigint := 0;
  result jsonb;
  owned jsonb;
  listings jsonb;
  notices jsonb;
  new_id uuid;
begin
  if not exists(select 1 from dirtline_private.config where key='api'
    and digest=pg_catalog.sha256(pg_catalog.convert_to(api_secret,'UTF8'))) then
    raise exception 'Forbidden' using errcode='42501';
  end if;
  if action not in ('state','store','garage','list','cancel','buy','ack','ride') or account is null or account<=0 then
    return jsonb_build_object('error','bad_request');
  end if;

  -- Serialize market mutations. Auction settlement and its receipt commit together.
  if action<>'state' or not exists(select 1 from dirtline_private.market_players where uid=account) then
    perform pg_advisory_xact_lock(491037721);
  end if;
  insert into dirtline_private.market_players(uid,display_name) values(account,coalesce(nullif(left(nickname,64),''),'Игрок'))
    on conflict do nothing;
  if nickname is not null then
    update dirtline_private.market_players set display_name=left(nickname,64)
      where uid=account and display_name is distinct from left(nickname,64);
  end if;
  update dirtline_private.market_players set starter_given=true where uid=account and not starter_given;
  if found then
    insert into dirtline_private.market_bikes(owner,model) values(account,'kayo-tt125');
  end if;

  if action='ride' then
    select * into model from dirtline_private.market_catalog where market_catalog.model=subject;
    if not found or request_id is null or (model.exclusive and instance is null) then
      return jsonb_build_object('error','not_owned');
    end if;
    if instance is not null and not exists(
      select 1 from dirtline_private.market_bikes b
      where b.id=instance and b.owner=account and b.model=subject
      and not exists(select 1 from dirtline_private.market_listings l where l.bike=b.id and l.status='open')
    ) then return jsonb_build_object('error','not_owned'); end if;
    insert into dirtline_private.race_sessions(uid,token,bike,market_bike) values(account,request_id,subject,instance)
    on conflict(uid) do update set token=excluded.token,bike=excluded.bike,market_bike=excluded.market_bike,
      started_at=clock_timestamp(),ticks=0,state=null,open=true;
    return jsonb_build_object('session',request_id);
  end if;

  if action<>'state' then
    if request_id is null then return jsonb_build_object('error','bad_request'); end if;
    select r.result into result from dirtline_private.market_requests r where r.uid=account and r.id=request_id;
    if not found then
      select balance into balance_now from dirtline_private.market_players where uid=account for update;
      result := '{}'::jsonb;
      if action='store' then
        select * into model from dirtline_private.market_catalog where market_catalog.model=subject;
        if not found or model.exclusive then return jsonb_build_object('error','store_unavailable'); end if;
        if exists(select 1 from dirtline_private.market_bikes where owner=account and market_bikes.model=subject) then
          return jsonb_build_object('error','already_owned');
        end if;
        if balance_now<model.price then return jsonb_build_object('error','balance'); end if;
        update dirtline_private.market_players set balance=balance-model.price where uid=account;
        insert into dirtline_private.market_bikes(owner,model) values(account,subject);
      elsif action='garage' then
        select * into garage from dirtline_private.market_garages where code=subject;
        if not found then return jsonb_build_object('error','bad_request'); end if;
        if balance_now<garage.cost then return jsonb_build_object('error','balance'); end if;
        spin := floor(random()*1000);
        select id into reward_model from (
          select id,sum(weight) over(order by id) as upto
          from jsonb_each_text(garage.odds) entry(id,raw)
          cross join lateral (select raw::integer as weight) w where weight>0
        ) tickets where upto>spin order by upto limit 1;
        if exists(select 1 from dirtline_private.market_bikes where owner=account and market_bikes.model=reward_model) then
          select c.duplicate into duplicate from dirtline_private.market_catalog c where c.model=reward_model;
        else
          insert into dirtline_private.market_bikes(owner,model) values(account,reward_model);
        end if;
        update dirtline_private.market_players set balance=balance-garage.cost+duplicate where uid=account;
        result := jsonb_build_object('model',reward_model,'duplicate',duplicate);
      elsif action='list' then
        if asking is null or asking not between 1 and 1000000000 then return jsonb_build_object('error','price'); end if;
        select * into item from dirtline_private.market_bikes where id=instance and owner=account;
        if not found or exists(select 1 from dirtline_private.market_listings where bike=instance and status='open')
          then return jsonb_build_object('error','not_owned'); end if;
        select count(*) into options_count from dirtline_private.market_bikes b where b.owner=account
          and not exists(select 1 from dirtline_private.market_listings l where l.bike=b.id and l.status='open');
        if options_count<=1 then return jsonb_build_object('error','last_bike'); end if;
        if exists(select 1 from dirtline_private.race_sessions where uid=account and market_bike=instance and open) then
          return jsonb_build_object('error','active_ride');
        end if;
        insert into dirtline_private.market_listings(bike,seller,price) values(instance,account,asking) returning id into new_id;
        result := jsonb_build_object('listing',new_id);
      elsif action in ('cancel','buy') then
        select * into offer from dirtline_private.market_listings where id=instance and status='open' for update;
        if not found then return jsonb_build_object('error','closed'); end if;
        if action='cancel' then
          if offer.seller<>account then return jsonb_build_object('error','not_owned'); end if;
          update dirtline_private.market_listings set status='cancelled' where id=offer.id;
        else
          if offer.seller=account then return jsonb_build_object('error','own_listing'); end if;
          if asking is distinct from offer.price then return jsonb_build_object('error','price_changed'); end if;
          if balance_now<offer.price then return jsonb_build_object('error','balance'); end if;
          select * into item from dirtline_private.market_bikes where id=offer.bike and owner=offer.seller for update;
          if not found then return jsonb_build_object('error','closed'); end if;
          take_home := offer.price*95/100;
          update dirtline_private.market_players set balance=balance-offer.price where uid=account;
          update dirtline_private.market_players set balance=balance+take_home where uid=offer.seller;
          update dirtline_private.market_bikes set owner=account,acquired_at=now() where id=item.id;
          update dirtline_private.market_listings set status='sold' where id=offer.id;
          insert into dirtline_private.market_trades(listing,bike,seller,buyer,price,fee)
            values(offer.id,item.id,offer.seller,account,offer.price,offer.price-take_home);
        end if;
      elsif action='ack' then
        update dirtline_private.market_trades set seen=true where seller=account and listing=instance;
      end if;
      insert into dirtline_private.market_requests(uid,id,result) values(account,request_id,result);
    end if;
  end if;

  select balance into balance_now from dirtline_private.market_players where uid=account;
  select jsonb_agg(jsonb_build_object('id',b.id,'model',b.model,'listing',l.id) order by b.acquired_at)
  into owned from dirtline_private.market_bikes b
    left join dirtline_private.market_listings l on l.bike=b.id and l.status='open' where b.owner=account;

  select jsonb_agg(to_jsonb(row_data)) into listings from (
    select l.id,b.model,l.price,l.published,p.display_name as seller,(l.seller=account) as mine
    from dirtline_private.market_listings l join dirtline_private.market_bikes b on b.id=l.bike
    join dirtline_private.market_players p on p.uid=l.seller
    where l.status='open'
      and (not coalesce((filters->>'mine')::boolean,false) or l.seller=account)
      and (coalesce(filters->>'models','')='' or b.model=any(string_to_array(filters->>'models',',')))
    order by case when filters->>'sort'='low' then l.price end asc,
      case when filters->>'sort'='high' then l.price end desc,l.published desc,l.id
    limit 80
  ) row_data;
  select jsonb_agg(jsonb_build_object('id',t.listing,'model',b.model,'net',t.price-t.fee)) into notices
    from (select * from dirtline_private.market_trades where seller=account and not seen order by created_at desc limit 20) t
    join dirtline_private.market_bikes b on b.id=t.bike;
  return jsonb_build_object('balance',balance_now,'owned',coalesce(owned,'[]'::jsonb),
    'listings',coalesce(listings,'[]'::jsonb),'notices',coalesce(notices,'[]'::jsonb),'result',coalesce(result,'{}'::jsonb));
end;
$$;
revoke all on function public.dirtline_market(text,bigint,text,text,uuid,text,bigint,uuid,jsonb) from public;
grant execute on function public.dirtline_market(text,bigint,text,text,uuid,text,bigint,uuid,jsonb) to anon;

insert into dirtline_private.market_catalog(model,price,duplicate,exclusive) values
('kayo-tt125',90000,8000,false),
('kayo-k1',120000,18000,false),
('progasi-super-max-300-pro',160000,30000,false),
('yamaha-yz85',230000,50000,false),
('yamaha-yz125',600000,90000,false),
('yamaha-yz450f',1000000,150000,false),
('kawasaki-kx85',250000,55000,false),
('kawasaki-kx112',330000,70000,false),
('kawasaki-kx250f',480000,95000,false),
('yamaha-yz250f',520000,105000,false),
('kawasaki-kx450f',750000,125000,false),
('honda-cr85r',270000,58000,false),
('honda-crf250r',550000,110000,false),
('honda-crf450r',800000,135000,false),
('yamaha-yz450f-monster-energy-edition',1500000,190000,true),
('fantic-xxf-450',1750000,220000,true);
insert into dirtline_private.market_garages(code,cost,odds) values
('wood',25000,'{"kayo-tt125":640,"kayo-k1":250,"progasi-super-max-300-pro":30,"yamaha-yz85":40,"yamaha-yz125":10,"yamaha-yz450f":0,"kawasaki-kx85":10,"kawasaki-kx112":10,"kawasaki-kx250f":0,"yamaha-yz250f":0,"kawasaki-kx450f":0,"honda-cr85r":10,"honda-crf250r":0,"honda-crf450r":0,"yamaha-yz450f-monster-energy-edition":0,"fantic-xxf-450":0}'),
('metal',40000,'{"kayo-tt125":280,"kayo-k1":320,"progasi-super-max-300-pro":120,"yamaha-yz85":140,"yamaha-yz125":30,"yamaha-yz450f":0,"kawasaki-kx85":30,"kawasaki-kx112":30,"kawasaki-kx250f":10,"yamaha-yz250f":10,"kawasaki-kx450f":0,"honda-cr85r":20,"honda-crf250r":10,"honda-crf450r":0,"yamaha-yz450f-monster-energy-edition":0,"fantic-xxf-450":0}'),
('modern',70000,'{"kayo-tt125":58,"kayo-k1":170,"progasi-super-max-300-pro":250,"yamaha-yz85":150,"yamaha-yz125":90,"yamaha-yz450f":30,"kawasaki-kx85":40,"kawasaki-kx112":40,"kawasaki-kx250f":40,"yamaha-yz250f":40,"kawasaki-kx450f":20,"honda-cr85r":30,"honda-crf250r":30,"honda-crf450r":10,"yamaha-yz450f-monster-energy-edition":1,"fantic-xxf-450":1}');
