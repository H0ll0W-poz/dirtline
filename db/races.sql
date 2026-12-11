create table dirtline_private.race_sessions (
  uid bigint primary key,
  token uuid not null,
  bike text not null,
  started_at timestamptz not null default clock_timestamp(),
  ticks integer not null default 0,
  state jsonb,
  open boolean not null default true
);
create table dirtline_private.race_records (
  uid bigint not null, bike text not null,
  duration double precision not null, distance double precision not null,
  scrapes integer not null, coins bigint not null, points integer not null,
  total_time double precision not null,
  primary key(uid,bike)
);
create function public.dirtline_race(
  api_secret text, account bigint, action text, session uuid default null,
  bike_id text default null, previous integer default null, frames integer default null,
  snapshot jsonb default null, finished boolean default false
) returns jsonb language plpgsql security definer set search_path=''
as $$
declare
  race dirtline_private.race_sessions%rowtype;
  rec jsonb;
  delta bigint;
  elapsed double precision;
  account_credits bigint;
  records jsonb;
begin
  if not exists(select 1 from dirtline_private.config where key='api'
    and digest=pg_catalog.sha256(pg_catalog.convert_to(api_secret,'UTF8'))) then
    raise exception 'Forbidden' using errcode='42501';
  end if;
  if action='start' then
    insert into dirtline_private.race_sessions(uid,token,bike)
      values(account,session,bike_id)
      on conflict(uid) do update set token=excluded.token,bike=excluded.bike,
        started_at=clock_timestamp(),ticks=0,state=null,open=true;
    return jsonb_build_object('session',session);
  elsif action in ('load','commit') then
    select * into race from dirtline_private.race_sessions where uid=account and token=session for update;
    if not found then return jsonb_build_object('error','session'); end if;
    if action='load' then
      return jsonb_build_object('state',race.state,'bike',race.bike,'ticks',race.ticks,'open',race.open,
        'wall',extract(epoch from clock_timestamp()-race.started_at));
    end if;
    if race.ticks=previous and race.open then
      elapsed := extract(epoch from clock_timestamp()-race.started_at);
      if frames<0 or race.ticks+frames>floor(elapsed*60)+12 then
        return jsonb_build_object('error','timing');
      end if;
      rec := snapshot->'records';
      if rec is not null then
        insert into dirtline_private.race_records(uid,bike,duration,distance,scrapes,coins,points,total_time)
        values(account,race.bike,(rec->>'duration')::double precision,(rec->>'distance')::double precision,
          (rec->>'scrapes')::integer,(rec->>'coins')::bigint,(rec->>'points')::integer,
          greatest(0,(rec->>'totalTime')::double precision-coalesce((race.state->'records'->>'totalTime')::double precision,0)))
        on conflict(uid,bike) do update set
          duration=greatest(dirtline_private.race_records.duration,excluded.duration),
          distance=greatest(dirtline_private.race_records.distance,excluded.distance),
          scrapes=greatest(dirtline_private.race_records.scrapes,excluded.scrapes),
          coins=greatest(dirtline_private.race_records.coins,excluded.coins),
          points=greatest(dirtline_private.race_records.points,excluded.points),
          total_time=dirtline_private.race_records.total_time+excluded.total_time;
      end if;
      delta := (snapshot->>'earned')::bigint-coalesce((race.state->>'earned')::bigint,0);
      if delta>0 then
        insert into dirtline_private.wallet(uid,credits) values(account,delta)
        on conflict(uid) do update set credits=dirtline_private.wallet.credits+excluded.credits;
      end if;
      update dirtline_private.race_sessions set ticks=race.ticks+frames,state=snapshot,open=not finished where uid=account;
      race.ticks := race.ticks+frames;
      race.state := snapshot;
    end if;
  end if;
  select credits into account_credits from dirtline_private.wallet where uid=account;
  select jsonb_object_agg(bike,jsonb_build_object('duration',duration,'distance',distance,'scrapes',scrapes,
    'coins',coins,'points',points,'totalTime',total_time)) into records
    from dirtline_private.race_records where uid=account;
  return jsonb_build_object('credits',coalesce(account_credits,0),'uid',account::text,'records',coalesce(records,'{}'::jsonb),
    'ticks',race.ticks,'earned',coalesce((race.state->>'earned')::bigint,0));
end;
$$;
revoke all on function public.dirtline_race(text,bigint,text,uuid,text,integer,integer,jsonb,boolean) from public;
grant execute on function public.dirtline_race(text,bigint,text,uuid,text,integer,integer,jsonb,boolean) to anon;
