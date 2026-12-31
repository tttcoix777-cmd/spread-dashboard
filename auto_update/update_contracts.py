"""Verified reset-contract registry and atomic, fail-closed dashboard publisher.
Legacy strategy engines remain unchanged; only this entry point is scheduled.
"""
import csv
import hashlib
import io
import json
import re
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from update_dow_nikkei import (ROOT, JST, PageParser, atomic, get_bytes, json_text,
                               csv_text, FIELDS, daily_csv, products_from_page, validate_history, merge)
from signal_engine import PARAMETERS, calculate, simulate
from update_metals import read_daily, derive, csv_text as metal_csv
from update_viewer import parse_daily

PAGE = 'https://www.tfx.co.jp/historical/cfd/'
CALENDAR = 'https://www.clickkabu365.jp/service/service02.html'
BASE = 'https://www.tfx.co.jp/kawase/document/PRT-010-CSV-015-'
SCHEDULE = '平日09:07〜13:47 JST（毎時07・27・47分）'
LEGS = {'nikkei225': ('N', '日経225', '日経225リセット付証拠金取引'),
        'ny_dow': ('D', 'NYダウ', 'NYダウリセット付証拠金取引'),
        'Gold': ('G', '金ETF', '金ETFリセット付証拠金取引'),
        'Silver': ('V', '銀ETF', '銀ETFリセット付証拠金取引'),
        'Platinum': ('P', 'プラチナETF', 'プラチナETFリセット付証拠金取引')}

class NotPublished(Exception):
    pass

def fetch_daily(url):
    # Only constructed official daily-report URLs are accepted.
    if not re.fullmatch(re.escape(BASE) + r'20\d{6}\.CSV', url):
        raise ValueError('Invalid official report URL')
    try:
        return get_bytes(url)
    except RuntimeError as exc:
        if 'HTTP Error 404:' in str(exc):
            raise NotPublished(url) from exc
        raise

def verify_contract(page, notice, entry):
    year = entry['year']
    parser, table = PageParser(), PageParser()
    parser.feed(page)
    table.feed(notice)
    selected, _ = products_from_page(page, year)
    for leg, (prefix, label, name) in LEGS.items():
        code = f'{prefix}{str(year)[2:]}/JPY'
        labels = [key for key, value in parser.labels.items()
                  if str(year) in value and ('Micro' not in value) and
                  parser.inputs.get(key, {}).get('value') == code]
        if len(labels) != 1 or label.replace('ETF','') not in parser.labels[labels[0]].replace(' ', ''):
            raise ValueError('Official product/code unverified: ' + code)
        rows = [r for r in table.tables if len(r) == 4 and r[0].startswith(name)
                and f'{year}年リセット' in r[0]]
        if len(rows) != 1:
            raise ValueError('Official lifecycle missing: ' + leg)
        values = []
        for cell in rows[0][1:]:
            m = re.search(r'(\d{4})年(\d{1,2})月(\d{1,2})日', cell)
            if not m:
                raise ValueError('Official lifecycle format changed')
            values.append(date(*map(int, m.groups())).isoformat())
        if dict(zip(('start','last_trade','reset'), values)) != entry['products'][leg]:
            raise ValueError('Official lifecycle differs: ' + leg)
    return selected

def parse_calendar(html, year):
    parser = PageParser()
    parser.feed(html)
    result, current = {leg: {} for leg in LEGS}, None
    for row in parser.tables:
        if row[0].startswith('取引カレンダー['):
            current = None
            for leg, (_, label, _) in LEGS.items():
                if f']{year}年リセット' in row[0] and f'[{label}]' in row[0]:
                    current = leg
        elif current and re.match(r'20\d\d/\d\d/\d\d', row[0]):
            day = row[0][:10].replace('/', '-')
            if len(row) != 6 or row[1] not in ('○','×') or row[3] not in ('○','×'):
                raise ValueError('Unrecognized official calendar')
            result[current][day] = {'exchange': row[1] == '○', 'trade': row[3] == '○'}
    if any(not days for days in result.values()):
        raise ValueError('Official per-product calendar unavailable')
    # The live calendar drops old dates. Retain the partial holiday verified in
    # https://www.clickkabu365.jp/newsfile/article/20261207-10 for /27 rebuilds.
    if year == 2027:
        for leg in ('ny_dow', 'Gold', 'Silver', 'Platinum'):
            result[leg].setdefault('2026-12-25', {'exchange': True, 'trade': False})
        # https://www.clickkabu365.jp/newsfile/article/20261209-10
        for leg in LEGS:
            result[leg].setdefault('2027-01-01', {'exchange': False, 'trade': False})
    return result

def freshness(calendar, latest, now):
    """Publication due by end of the retry window on next TFX business day.
    Unknown dates fail closed; Japanese bank holidays are NOT automatically TFX holidays.
    """
    today = now.date().isoformat()
    due = []
    for leg, days in calendar.items():
        if today not in days:
            raise ValueError('Official calendar does not cover today: ' + leg)
        trades = [d for d, flags in days.items() if flags['trade'] and d <= today]
        for day in trades:
            next_days = [d for d, flags in days.items() if d > day and flags['exchange']]
            if not next_days:
                continue
            deadline = datetime.fromisoformat(min(next_days) + 'T13:55:00+09:00')
            if now >= deadline:
                due.append(day)
    expected = max(due) if due else latest
    future = []
    for days in calendar.values():
        future += [datetime.fromisoformat(d + 'T13:55:00+09:00') for d, f in days.items()
                   if f['exchange'] and datetime.fromisoformat(d + 'T13:55:00+09:00') > now]
    if not future:
        raise ValueError('Future official calendar unavailable')
    valid_until = min(min(future), datetime.fromisoformat(min(max(x) for x in calendar.values())+'T23:59:59+09:00'))
    return expected, valid_until.isoformat()

def build(entry, selected, reports, calendar=None):
    year = entry['year']
    indices, metals, viewer = [], [], []
    for day, raw in reports:
        if day < min(v['start'] for v in entry['products'].values()):
            continue
        # Null/closed days never get substituted with a settlement price or another contract.
        groups = [r for r in parse_daily(raw, day) if r['contract'] == str(year)]
        if len(groups) != 1:
            raise ValueError('Missing/duplicate metal contract: '+day)
        viewer += groups
        closed_indices = {
            leg for leg in ('nikkei225', 'ny_dow')
            if (calendar or {}).get(leg, {}).get(day, {}).get('trade') is False
        }
        index_row = daily_csv(raw, day, selected, closed_legs=closed_indices)
        if index_row is not None:
            indices.append(index_row)
        for leg in ('Gold','Silver','Platinum'):
            if groups[0][leg] is None and (not calendar or calendar[leg].get(day, {}).get('trade', True)):
                raise ValueError('Unverified missing price: '+leg+' '+day)
        if all(groups[0][leg] is not None for leg in ('Silver','Platinum')):
            metals.append(read_daily(raw, day, year))
    validate_history(indices)
    merge(indices[:1], indices[1:], .20)
    for leg in ('Gold','Silver','Platinum'):
        prices = [r[leg] for r in viewer if r[leg] is not None]
        if any(abs(b/a-1) > .20 for a,b in zip(prices,prices[1:])):
            raise ValueError('Abnormal price move: '+leg)
    if len(metals) < 7:
        raise ValueError('V3 requires 7 common trading days')
    if sum(all(r[k] is not None for k in ('Gold','Silver','Platinum')) for r in viewer) < 7:
        raise ValueError('Insufficient common metal history')
    return indices, metals, viewer

def run(root=ROOT, site=None, now=None, fetch=get_bytes, daily_fetch=fetch_daily):
    site = site or root.parent/'dist'
    now = now or datetime.now(JST)
    stamp = now.isoformat(timespec='seconds')
    status_paths = [site/'dow-nikkei-status.json', site/'silver-platinum-status.json', site/'metals-viewer-status.json']
    old = [json.loads(p.read_text(encoding='utf-8')) if p.exists() else {} for p in status_paths]
    common = {'last_attempt_at': stamp, 'schedule_time_jst': SCHEDULE, 'signals_allowed': False}
    try:
        registry = json.loads((root/'contracts.json').read_text(encoding='utf-8'))
        frozen = json.loads((root/'frozen_settings.json').read_text(encoding='utf-8'))
        if any(frozen['parameters'].get(k) != v for k,v in PARAMETERS.items()):
            raise ValueError('Frozen B/C2 parameters changed')
        page = fetch(PAGE).decode('utf-8')
        calendar_html = fetch(CALENDAR).decode('utf-8')
        published = sorted(set(re.findall(r'PRT-010-CSV-015-(20\d{6})\.CSV', page)))
        if not published:
            raise NotPublished('Official daily report list unavailable')
        last = datetime.strptime(published[-1], '%Y%m%d').date()
        if last >= now.date():
            raise ValueError('Unfinished/future trading date')
        prepared, candidate_errors = {}, {}
        for entry in registry['contracts']:
            if all(v['last_trade'] < now.date().isoformat() for v in entry['products'].values()):
                continue
            try:
                selected = verify_contract(page, fetch(entry['source']).decode('utf-8'), entry)
                calendar = parse_calendar(calendar_html, entry['year'])
                cache = root/'logs/raw'
                cache.mkdir(parents=True, exist_ok=True)
                start = date.fromisoformat(min(x['start'] for x in entry['products'].values()))
                published_dates = set(published)
                days = [start+timedelta(days=i) for i in range((last-start).days+1)
                        if (start+timedelta(days=i)).weekday() < 5]
                days = [day for day in days if day.strftime('%Y%m%d') in published_dates
                        or not all(rows.get(day.isoformat(), {}).get('trade') is False
                                   for rows in calendar.values())]
                def load(day):
                    compact = day.strftime('%Y%m%d')
                    path = cache/(compact+'.CSV')
                    try:
                        raw = path.read_bytes() if path.exists() and compact != published[-1] else daily_fetch(BASE+compact+'.CSV')
                    except NotPublished:
                        # An absent weekday report is not assumed to be a holiday.
                        raise ValueError('Unverified report gap: '+day.isoformat())
                    if path.exists() and path.read_bytes() != raw:
                        raise ValueError('Previously verified official source changed: '+day.isoformat())
                    path.write_bytes(raw)
                    return day.isoformat(), raw
                with ThreadPoolExecutor(max_workers=4) as pool:
                    reports = list(pool.map(load, days))
                indices, metals, viewer = build(entry, selected, reports, calendar)
                # Save each candidate independently; promotion only after all validation succeeds.
                bundle = {'year':entry['year'], 'indices':indices, 'metals':metals, 'viewer':viewer,
                          'sources':[{'date':d,'url':BASE+d.replace('-','')+'.CSV','sha256':hashlib.sha256(b).hexdigest()} for d,b in reports]}
                atomic(root/f"data/contracts/{entry['year']}.json", json_text(bundle))
                prepared[entry['year']] = (entry, selected, calendar, bundle)
            except Exception as exc:
                candidate_errors[str(entry['year'])] = str(exc)
        eligible = [y for y,(e,s,c,b) in prepared.items()
                    if all(x['start'] <= now.date().isoformat() <= x['last_trade'] for x in e['products'].values())]
        if not eligible:
            raise ValueError('No verified contract in trading period: '+json.dumps(candidate_errors,ensure_ascii=False))
        year = max(eligible)
        entry, selected, calendar, bundle = prepared[year]
        indices, metals, viewer = bundle['indices'], bundle['metals'], bundle['viewer']
        latest = min(indices[-1]['date'], metals[-1]['Date'], max(r['date'] for r in viewer if all(r[k] is not None for k in ('Gold','Silver','Platinum'))))
        expected, valid_until = freshness(calendar, latest, now)
        common.update(candidate_errors=candidate_errors, contract_year=year, product_codes={k:f'{v[0]}{str(year)[2:]}/JPY' for k,v in LEGS.items()},
                      valid_until=valid_until, expected_trade_date=expected, verified_lifecycle=entry['products'])
        if latest < expected:
            raise NotPublished('Official data not yet published for expected trading day '+expected)
        # Archive each outgoing active year before replacing strategy inputs.
        previous_year = old[0].get('contract_year', 2026)
        archive = root/f'data/archive/{previous_year}'
        if previous_year != year and not archive.exists():
            archive.mkdir(parents=True)
            for p in [root/'data/prices.csv', root/'data/signals.csv', root/'data/latest.json', *status_paths, site/'silver-platinum.csv', site/'metals-viewer.json']:
                if p.exists():
                    shutil.copy2(p, archive/p.name)
        if previous_year != year:
            log = root/'data/rollovers.json'
            events = json.loads(log.read_text(encoding='utf-8')) if log.exists() else []
            events.append({'at':stamp,'from':previous_year,'to':year,'source':entry['source'],
                           'c2_days':len(indices),'v3_days':len(metals), 'reason':'verified lifecycle and common history'})
            atomic(log,json_text(events))
        common.update(update_status='UPDATED' if old[0].get('data_date') != latest or previous_year != year else 'NO_NEW_DATA',
                      error='', signals_allowed=True, last_success_at=stamp, data_date=latest)
        indicators = calculate(indices)
        index_status = {**common, 'products':selected,'history':indices,'latest':indicators[-1],
                        'sources':bundle['sources'],'history_days':len(indices),'frozen_parameters':PARAMETERS,
                        'positions':{k:simulate(indicators,field) for k,field in [('B','signal_b'),('C2','signal_c2')]}}
        metal_status = {**common,'data_date':metals[-1]['Date'],'latest':derive(metals)[-1], 'history_days':len(metals),'v3_frozen':True}
        viewer_old = json.loads((site/'metals-viewer.json').read_text(encoding='utf-8'))
        merged = {(r['date'],r['contract']):r for r in viewer_old['rows']}
        merged.update({(r['date'],r['contract']):r for r in viewer})
        viewer_old.update(rows=sorted(merged.values(),key=lambda r:(r['date'],r['contract'])))
        sources = {r['date']:r for r in viewer_old['sources']}
        sources.update({r['date']:r for r in bundle['sources']})
        viewer_old['sources'] = sorted(sources.values(),key=lambda r:r['date'])
        viewer_status = {**common,'history_days':sum(all(r[k] is not None for k in ('Gold','Silver','Platinum')) for r in viewer)}
        # Status files are the publication commit marker; failures never authorize new entries.
        atomic(root/'data/prices.csv',csv_text(indices,FIELDS))
        atomic(root/'data/latest.json',json_text(indicators[-1]))
        atomic(root/'data/signals.csv',csv_text(indicators,FIELDS+['spread','ma20','ma50','spread_10d_change','signal_b','signal_c2','signal_state']))
        atomic(site/'dow-nikkei.csv',csv_text(indices,FIELDS))
        atomic(site/'silver-platinum.csv',metal_csv(metals))
        atomic(site/'metals-viewer.json',json_text(viewer_old))
        for path,value in zip(status_paths,[index_status,metal_status,viewer_status]):
            atomic(path,json_text(value))
        atomic(root/'data/status.json',json_text(index_status))
        atomic(root/'data/metals-status.json',json_text(metal_status))
        print(json.dumps({'status':common,'c2_days':len(indices),'v3_days':len(metals),'metal_days':viewer_status['history_days']},ensure_ascii=False))
        atomic(root/('logs/contracts-'+now.strftime('%Y%m%dT%H%M%S')+'.json'),json_text(common))
        return 0
    except Exception as exc:
        state = 'OFFICIAL_DATA_PENDING' if isinstance(exc,NotPublished) else 'DATA UPDATE ERROR'
        common.pop('last_success_at', None)
        common.pop('data_date', None)
        for path,prior in zip(status_paths,old):
            atomic(path,json_text({**prior,**common,'signals_allowed':False,'update_status':state,'error':str(exc)}))
        atomic(root/'data/status.json',status_paths[0].read_text(encoding='utf-8'))
        atomic(root/'data/metals-status.json',status_paths[1].read_text(encoding='utf-8'))
        atomic(root/('logs/contracts-'+now.strftime('%Y%m%dT%H%M%S')+'.json'),json_text({**common,'update_status':state,'error':str(exc)}))
        print(state+': '+str(exc))
        return 0 if isinstance(exc,NotPublished) else 1

if __name__ == '__main__':
    raise SystemExit(run())
