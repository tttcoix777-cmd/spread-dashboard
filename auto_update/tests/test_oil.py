import csv
import io
import json
from datetime import datetime
from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import update_oil as oil

def tfx(day,close):
    stamp=day.replace("-","")
    rows=[["H00","PRT-010-CSV-015","20261222",stamp,"0","051000"],
          ["D01",stamp,"2","C27/JPY","原油ETFリセット付証拠金取引(2027年リセット)","5780","5780","090000","5890","100000","5700","010000",str(close),"055900","5800","1","-26","0","3719","25346"],
          ["F90","PRT-010-CSV-015","20261222",stamp,"1","051000"]]
    buf=io.StringIO();csv.writer(buf).writerows(rows);return buf.getvalue().encode("cp932")

def news(morning,price=81530,month=5):
    man,rest=divmod(price,10000)
    return f'<html><h1>東京石油夜間引け＝原油{month}月限は３３０円高の{man}万{rest}円</h1><time>{morning.replace("-","/")}(火) 06:10</time><pre>午前６時現在\n ドバイ原油 2027/{month:02d} {price:,} +330 60\n</pre></html>'.encode()

class OilTests(unittest.TestCase):
    def test_parsers(self):
        self.assertEqual(oil.daily_wti(tfx("2026-12-21",5785),"2026-12-21")["wti_close"],5785)
        parsed=oil.parse_report(news("2026-12-22"),"https://fu.minkabu.jp/news/740229")
        self.assertEqual((parsed["date"],parsed["dubai_contract"],parsed["dubai_close"]),("2026-12-21","2027-05",81530))
        self.assertEqual(oil.news_links(b'<a href="/news/123">'+oil.TITLE.encode()+b'</a>'),["https://fu.minkabu.jp/news/123"])
        with self.assertRaises(ValueError):oil.daily_wti(tfx("2026-12-21",5785),"2026-12-22")
        with self.assertRaises(ValueError):oil.parse_report(news("2026-12-22").replace(b"81,530",b"81,540"),"https://fu.minkabu.jp/news/740229")
    def test_time_basis(self):
        self.assertIn("夏時間",oil.time_basis("2026-10-30"))
        self.assertIn("冬時間",oil.time_basis("2026-11-02"))
        self.assertIn("夏時間",oil.time_basis("2027-03-15"))
    def test_update_and_pending(self):
        base={"schema_version":1,"status":"SEEDED","last_success_at":None,"data_date":"2026-12-21","latest_wti_date":"2026-12-21","rows":[{**oil.daily_wti(tfx("2026-12-21",5785),"2026-12-21"),**oil.parse_report(news("2026-12-22"),"https://fu.minkabu.jp/news/740229")}]}
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/"oil-data.json";p.write_text(json.dumps(base),encoding="utf-8")
            def fetch_tfx(u):
                if u==oil.TFX:return b"PRT-010-CSV-015-20261221.CSV PRT-010-CSV-015-20261222.CSV"
                return tfx("2026-12-21",5785) if "20261221" in u else tfx("2026-12-22",5840)
            def fetch_news(u):
                if u.endswith("/740229"):return news("2026-12-22")
                if u.endswith("/740999"):return news("2026-12-23",82000)
                return ('<a href="/news/740999">'+oil.TITLE+'</a>').encode()
            n=datetime.fromisoformat("2026-12-23T11:00:00+09:00")
            self.assertEqual(oil.run(p,n,fetch_tfx,fetch_news,lambda _:None),0)
            data=json.loads(p.read_text())
            self.assertEqual(data["data_date"],"2026-12-22");self.assertEqual(data["rows"][-1]["dubai_close"],82000)
            p.write_text(json.dumps(base),encoding="utf-8")
            def unavailable(u):
                if u.endswith("/740229"):return news("2026-12-22")
                raise OSError("news unavailable")
            self.assertEqual(oil.run(p,n,fetch_tfx,unavailable,lambda _:None),1)
            data=json.loads(p.read_text());self.assertEqual(data["data_date"],"2026-12-21")
            self.assertEqual(data["latest_wti_date"],"2026-12-22")
            self.assertIsNone(data["rows"][-1]["dubai_close"])

if __name__=="__main__":unittest.main()
