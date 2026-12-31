import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import update_contracts as u
from update_dow_nikkei import daily_csv

class ContractTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/'auto_update';self.root.mkdir()
        self.site=self.root.parent/'dist';self.site.mkdir()
        for name in ('contracts.json','frozen_settings.json'):
            shutil.copy2(ROOT/name,self.root/name)
        shutil.copytree(ROOT/'logs/raw',self.root/'logs/raw')
        (self.root/'data').mkdir()
        for name in ('prices.csv','signals.csv','latest.json'):
            shutil.copy2(ROOT/'data/archive/2026'/name,self.root/'data'/name)
        for name in ('dow-nikkei-status.json','silver-platinum-status.json','metals-viewer-status.json','silver-platinum.csv','metals-viewer.json'):
            shutil.copy2(ROOT/'data/archive/2026'/name,self.site/name)
        self.now=datetime(2026,12,14,6,tzinfo=u.JST)
        self.fixture=ROOT/'tests/fixtures'
    def fetch(self,url):
        name='official-2027.html' if url==u.PAGE else 'calendar-2027.html' if url==u.CALENDAR else 'lifecycle-2027.html'
        return (self.fixture/name).read_bytes()
    def daily(self,url):
        return (ROOT/'logs/raw'/(url[-12:-4]+'.CSV')).read_bytes()
    def execute(self,**kwargs):
        with contextlib.redirect_stdout(io.StringIO()):
            code=u.run(self.root,self.site,self.now,kwargs.get('fetch',self.fetch),kwargs.get('daily_fetch',self.daily))
        return code,json.loads((self.site/'dow-nikkei-status.json').read_text(encoding='utf-8'))
    def test_verified_2027_all_five_and_rollover_idempotent(self):
        code,s=self.execute();self.assertEqual(code,0);self.assertTrue(s['signals_allowed'])
        self.assertEqual(s['contract_year'],2027);self.assertEqual(s['history_days'],64)
        self.assertEqual(s['product_codes']['Gold'],'G27/JPY')
        self.assertEqual(s['products']['nikkei225']['code'],'N27/JPY')
        self.assertEqual(len(json.loads((self.root/'data/rollovers.json').read_text())),1)
        self.assertEqual(self.execute()[0],0)
        self.assertEqual(len(json.loads((self.root/'data/rollovers.json').read_text())),1)
        self.assertEqual((self.root/'data/archive/2026/prices.csv').read_bytes(),(ROOT/'data/archive/2026/prices.csv').read_bytes())
    def test_fetch_failure_keeps_last_success_and_prices(self):
        self.execute();before=(self.root/'data/prices.csv').read_bytes()
        def fail(url):raise OSError('network down')
        code,s=self.execute(fetch=fail)
        self.assertEqual(code,1);self.assertFalse(s['signals_allowed']);self.assertIn('network down',s['error'])
        self.assertEqual((self.root/'data/prices.csv').read_bytes(),before)
        self.assertEqual(s['last_success_at'],self.now.isoformat(timespec='seconds'))
    def test_official_unpublished_distinct_and_no_new_entries(self):
        self.execute();self.now=self.now.replace(hour=14)
        code,s=self.execute();self.assertEqual(code,0)
        self.assertEqual(s['update_status'],'OFFICIAL_DATA_PENDING');self.assertFalse(s['signals_allowed'])
    def test_mixed_contract_rejected(self):
        entry=json.loads((ROOT/'contracts.json').read_text())['contracts'][0]
        selected=u.verify_contract(self.fetch(u.PAGE).decode(),self.fetch('notice').decode(),entry)
        raw=(ROOT/'logs/raw/20261210.CSV').read_bytes().replace(b'N27/JPY',b'N26/JPY')
        with self.assertRaises(ValueError):daily_csv(raw,'2026-12-10',selected)
    def test_one_index_closed_on_christmas(self):
        entry=json.loads((ROOT/'contracts.json').read_text())['contracts'][0]
        selected=u.verify_contract(self.fetch(u.PAGE).decode(),self.fetch('notice').decode(),entry)
        day='2026-12-25'
        raw=(ROOT/'logs/raw/20261225.CSV').read_bytes()
        self.assertIsNone(daily_csv(raw,day,selected,closed_legs={'ny_dow'}))
        # The same OHLC placeholder is an error without calendar confirmation.
        with self.assertRaises(ValueError):
            daily_csv(raw,day,selected)
        # A holiday in one leg must not conceal a missing/misidentified open leg.
        with self.assertRaisesRegex(ValueError,'欠損・重複'):
            daily_csv(raw.replace(b'N27/JPY',b'N28/JPY'),day,selected,closed_legs={'ny_dow'})
        # A valid quote contradicts a closed flag and must not be discarded.
        with self.assertRaisesRegex(ValueError,'カレンダー'):
            daily_csv(raw,day,selected,closed_legs={'nikkei225','ny_dow'})
    def test_insufficient_history_stops(self):
        entry=json.loads((ROOT/'contracts.json').read_text())['contracts'][0]
        selected=u.verify_contract(self.fetch(u.PAGE).decode(),self.fetch('notice').decode(),entry)
        with self.assertRaisesRegex(ValueError,'50'):
            u.build(entry,selected,[('2026-12-10',(ROOT/'logs/raw/20261210.CSV').read_bytes())])
    def test_unverified_lifecycle_stops(self):
        def fetch(url):return self.fetch(url).replace(b'2027',b'2028') if '/article/' in url else self.fetch(url)
        code,s=self.execute(fetch=fetch);self.assertEqual(code,1);self.assertFalse(s['signals_allowed'])
    def test_future_incomplete_candidate_does_not_switch(self):
        registry=json.loads((self.root/'contracts.json').read_text());registry['contracts'].append({**registry['contracts'][0],'year':2028})
        (self.root/'contracts.json').write_text(json.dumps(registry))
        code,s=self.execute();self.assertEqual(code,0);self.assertEqual(s['contract_year'],2027);self.assertIn('2028',s['candidate_errors'])
    def test_calendar_weekend_bank_holiday_and_unknown(self):
        calendar=u.parse_calendar(self.fetch(u.CALENDAR).decode(),2027)
        self.assertFalse(calendar['Gold']['2026-12-12']['trade'])
        expected,until=u.freshness(calendar,'2026-12-10',datetime(2026,12,13,20,tzinfo=u.JST))
        self.assertEqual(expected,'2026-12-10');self.assertEqual(until,'2026-12-14T13:55:00+09:00')
        # Official TFX closure differs from Japanese bank holidays.
        synthetic={leg:{'2026-12-24':{'exchange':True,'trade':True},'2026-12-25':{'exchange':False,'trade':False},'2026-12-26':{'exchange':False,'trade':False},'2026-12-27':{'exchange':False,'trade':False},'2026-12-28':{'exchange':True,'trade':True},'2026-12-29':{'exchange':True,'trade':True}} for leg in u.LEGS}
        self.assertEqual(u.freshness(synthetic,'2026-12-24',datetime(2026,12,27,20,tzinfo=u.JST))[1],'2026-12-28T13:55:00+09:00')
        with self.assertRaises(ValueError):u.freshness(calendar,'2026-12-10',datetime(2027,1,1,tzinfo=u.JST))
    def test_missing_daily_report_and_changed_source_stop(self):
        self.execute();before=(self.site/'silver-platinum.csv').read_bytes()
        def bad(url):return self.daily(url).replace(b'N27/JPY',b'N28/JPY')
        code,s=self.execute(daily_fetch=bad);self.assertEqual(code,1);self.assertFalse(s['signals_allowed'])
        self.assertEqual((self.site/'silver-platinum.csv').read_bytes(),before)
    def test_cross_language_strategy_and_common_metals(self):
        self.execute()
        bundle=json.loads((self.root/'data/contracts/2027.json').read_text())
        script = "const E=require('./dist/engine.js');let s='';process.stdin.on('data',c=>s+=c);process.stdin.on('end',()=>{const x=JSON.parse(s);console.log(JSON.stringify({indices:E.derive(x.indices.map(r=>Object.fromEntries(Object.entries(r).map(([k,v])=>[k.toLowerCase(),v]))),'indices'),metals:E.derive(x.metals.map(r=>Object.fromEntries(Object.entries(r).map(([k,v])=>[k.toLowerCase(),v]))),'metals')}));});"
        js=json.loads(subprocess.run(['node','-e',script],input=json.dumps(bundle),capture_output=True,text=True,check=True,cwd=ROOT.parent).stdout)
        for py,j in zip(u.calculate(bundle['indices']),js['indices']):
            self.assertEqual(py['spread'],j['spread']);self.assertEqual(bool(py['signal_c2']),j['c2']);self.assertEqual(bool(py['signal_b']),j['b'])
        for py,j in zip(u.derive(bundle['metals']),js['metals']):
            self.assertEqual(py['spread'],j['spread']);self.assertEqual(py['v3'],j['v3'])
        self.assertEqual(len(bundle['indices']),64);self.assertEqual(len(bundle['metals']),64)
        self.assertTrue(all(r['contract']=='2027' and all(r[k] is not None for k in ('Gold','Silver','Platinum')) for r in bundle['viewer']))

if __name__=='__main__':unittest.main()
