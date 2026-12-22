"""Independent oil monitor, using TFX final closing prices and public night-close reports.
No strategy/backtest/ordering. Failure retains verified rows and reports incomplete data.
"""
import csv
import io
import json
import math
import re
import sys
import time
import unicodedata
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen

from update_dow_nikkei import JST, ROOT, atomic, get_bytes, json_text

TFX = "https://www.tfx.co.jp/historical/cfd/"
CSV_BASE = "https://www.tfx.co.jp/kawase/document/PRT-010-CSV-015-"
NEWS = "https://fu.minkabu.jp/news"
CODE = "C27/JPY"
LAST_TRADE = "2027-12-16"
TITLE = "東京石油夜間引け"
# Fixed maximum requests; do not use retries or alternate hosts for denied news requests.
MAX_NEWS_PAGES = 12

def news_bytes(url):
    p = urlparse(url)
    if p.scheme != "https" or p.hostname != "fu.minkabu.jp" or not re.fullmatch(r"/news(?:/\d+)?", p.path):
        raise ValueError("未許可の報道URL")
    with urlopen(Request(url, headers={"User-Agent": "OilSpreadMonitor/1.0"}), timeout=12) as r:
        if urlparse(r.url).hostname != "fu.minkabu.jp":
            raise ValueError("報道サイトの外部転送")
        data = r.read(2_000_001)
        if len(data) > 2_000_000:
            raise ValueError("報道ページのサイズ超過")
        return data

class NewsParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.link = None
        self.text = []
        self.headings = []
        self.heading = None
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style"):
            self.skip += 1
        if tag == "a":
            self.link = [a.get("href", ""), []]
        if tag == "h1":
            self.heading = []
        if tag in ("br", "p", "div", "pre", "tr", "li", "time"):
            self.text.append("\n")

    def handle_data(self, value):
        if self.skip:
            return
        self.text.append(value)
        if self.link is not None:
            self.link[1].append(value)
        if self.heading is not None:
            self.heading.append(value)

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        if tag == "a" and self.link is not None:
            self.links.append((self.link[0], "".join(self.link[1])))
            self.link = None
        if tag == "h1" and self.heading is not None:
            self.headings.append("".join(self.heading))
            self.heading = None
        if tag in ("p", "div", "pre", "tr", "li", "time"):
            self.text.append("\n")

def news_links(raw):
    p = NewsParser(); p.feed(raw.decode("utf-8"))
    found = []
    for url, title in p.links:
        dest = urljoin(NEWS, url)
        if TITLE in title and re.fullmatch(r"https://fu\.minkabu\.jp/news/\d+", dest) and dest not in found:
            found.append(dest)
    return found

def parse_report(raw, source):
    p = NewsParser(); p.feed(raw.decode("utf-8"))
    headline = next((unicodedata.normalize("NFKC", h) for h in p.headings if TITLE in h), "")
    m = re.search(r"原油\s*(\d{1,2})月限は.*?の\s*(?:(\d+)万)?([\d,]*)円", headline)
    if not m or not (m[2] or m[3]):
        raise ValueError("原油代表限月の見出しを確認できません")
    month = int(m[1])
    price = int(m[2] or 0)*10000 + int(m[3].replace(",","") or 0)
    text = unicodedata.normalize("NFKC", "".join(p.text))
    pub = re.search(r"(20\d{2})[/-](\d{1,2})[/-](\d{1,2})\s*(?:\([^)]*\))?\s+06:\d{2}", text)
    if not pub or not re.search(r"午前\s*6\s*時", text) or not 0 < price < 1000000:
        raise ValueError("6時報道・配信日を確認できません")
    morning = date(*map(int, pub.groups()))
    # Require the headline quote to agree with the article's explicitly year/month-tagged table.
    found = []
    for tm in re.finditer(r"ドバイ原油\s+(20\d{2})/(\d{1,2})\s+([\d,]+)\s+", text):
        yr, mo, value = int(tm[1]), int(tm[2]), int(tm[3].replace(",",""))
        if month == mo and price == value and 0 <= (yr-morning.year)*12 + mo-morning.month <= 15:
            found.append(f"{yr:04d}-{mo:02d}")
    if len(set(found)) != 1:
        raise ValueError("代表限月と記事表の終値・年限が不一致")
    return {"date":(morning-timedelta(days=1)).isoformat(), "report_date":morning.isoformat(),
            "dubai_contract":found[0],"dubai_close":price,"dubai_source":source}

def daily_wti(raw, day):
    records=list(csv.reader(io.StringIO(raw.decode("cp932"))))
    stamp=day.replace("-","")
    if not records or len(records[0])<4 or records[0][:2]!=["H00","PRT-010-CSV-015"] or records[0][3]!=stamp:
        raise ValueError("TFX帳票日付不一致: "+day)
    lines=[r for r in records if r and r[0]=="D01"]
    foot=[r for r in records if r and r[0]=="F90"]
    if len(foot)!=1 or len(foot[0])<5 or int(foot[0][4])!=len(lines):
        raise ValueError("TFX帳票欠損")
    candidates=[r for r in lines if len(r)==20 and r[3]==CODE]
    if len(candidates)!=1:
        raise ValueError("WTI 2027年限の行が欠損・重複: "+day)
    r=candidates[0]
    if r[1]!=stamp or not r[4].startswith("原油ETFリセット付証拠金取引") or "(2027年リセット)" not in r[4]:
        raise ValueError("WTI商品名・年限不一致")
    opening, high, low, close=[float(r[i].replace(",","")) for i in (6,8,10,12)]
    if not all(math.isfinite(v) and v>0 for v in (opening,high,low,close)) or not low<=close<=high or not low<=opening<=high:
        raise ValueError("WTI OHLC異常")
    volume=int(r[18].replace(",",""))
    if volume<=0:
        raise ValueError("WTI終値は実取引未確認")
    return {"date":day,"wti_contract":CODE,"wti_close":close,"wti_volume":volume,
            "wti_source":CSV_BASE+stamp+".CSV","time_basis":time_basis(day)}

def time_basis(day):
    d=date.fromisoformat(day); y=d.year
    # US Eastern daylight saving is effective by the following Monday's trading session.
    march=date(y,3,1);nov=date(y,11,1)
    start=march+timedelta(days=(6-march.weekday())%7+8)
    end=nov+timedelta(days=(6-nov.weekday())%7+1)
    return "夏時間: WTI 05:00 / ドバイ 06:00" if start<=d<end else "冬時間: 原則両方 06:00"

def discover_reports(needed, fetch_news, pause=time.sleep):
    found={}; seen=set()
    for page in range(1,MAX_NEWS_PAGES+1):
        url=NEWS+"?category=commodity"+("" if page==1 else "&page="+str(page))
        for link in news_links(fetch_news(url)):
            if link in seen:continue
            seen.add(link)
            item=parse_report(fetch_news(link),link)
            d=item["date"]
            if d in needed:
                if d in found and found[d]!=item:raise ValueError("同日報道が不一致: "+d)
                found[d]=item
            if needed<=set(found):return found
        pause(.2)
    return found

def validate_seed(payload):
    rows=payload["rows"]
    if payload.get("schema_version")!=1 or not rows or rows!=sorted(rows,key=lambda r:r["date"]) or len({r["date"] for r in rows})!=len(rows):
        raise ValueError("原油履歴形式が不正")
    for r in rows:
        date.fromisoformat(r["date"])
        if r["wti_contract"]!=CODE or not math.isfinite(r["wti_close"]) or r["wti_close"]<=0:
            raise ValueError("WTI年限・価格不正")
        if r["dubai_close"] is not None and (not math.isfinite(r["dubai_close"]) or r["dubai_close"]<=0 or r["report_date"]!=(date.fromisoformat(r["date"])+timedelta(days=1)).isoformat() or not re.fullmatch(r"20\d{2}-\d{2}",r["dubai_contract"] or "")):
            raise ValueError("ドバイ終値・報道日が不正")
    return rows

def run(path=None, now=None, fetch_tfx=get_bytes, fetch_news=news_bytes, pause=time.sleep):
    path=path or ROOT.parent/"dist/oil-data.json"
    now=now or datetime.now(JST);today=now.date().isoformat()
    payload=json.loads(path.read_text(encoding="utf-8"))
    prior=validate_seed(payload)
    rowmap={r["date"]:dict(r) for r in prior}
    status={"last_attempt_at":now.isoformat(timespec="seconds"),"error":"","status":"ERROR"}
    try:
        if today>LAST_TRADE:raise ValueError("WTI C27年限の取引期間外。次年限の確認が必要です")
        page=fetch_tfx(TFX).decode("utf-8")
        published=sorted(set(re.findall(r"PRT-010-CSV-015-(20\d{6})\.CSV",page)))
        dates=[datetime.strptime(d,"%Y%m%d").date().isoformat() for d in published]
        if not dates or dates[-1]>=today or dates[-1]<prior[-1]["date"]:
            raise ValueError("TFX最新公開日を確認できません")
        if (now.date()-date.fromisoformat(dates[-1])).days>4:
            raise ValueError("TFX最終公開日が4暦日より古い")
        if prior[-1]["date"]<dates[0]:
            raise ValueError("未収録日が公式直近公開範囲外。履歴の照合が必要")
        # Verify latest known close against official CSV; never substitute settlement.
        last=prior[-1]
        actual=daily_wti(fetch_tfx(CSV_BASE+last["date"].replace("-","")+".CSV"),last["date"])
        if actual["wti_close"]!=last["wti_close"]:
            raise ValueError("保存WTI終値と公式終値が不一致")
        newdates=[d for d in dates if d>last["date"]]
        # On first verification, validate the already-recorded article itself.
        if not payload.get("last_success_at"):
            du=next(r for r in reversed(prior) if r["dubai_close"] is not None)
            checked=parse_report(fetch_news(du["dubai_source"]),du["dubai_source"])
            if any(checked[k]!=du[k] for k in ["date","report_date","dubai_contract","dubai_close"]):
                raise ValueError("保存ドバイ終値と記事が不一致")
        for d in newdates:
            w=daily_wti(fetch_tfx(CSV_BASE+d.replace("-","")+".CSV"),d)
            rowmap[d]={**w,"report_date":None,"dubai_contract":None,"dubai_close":None,"dubai_source":None}
        # Previously missing recent days are retried; old seed gaps remain explicit.
        needed={d for d in dates if d in rowmap and rowmap[d]["dubai_close"] is None}
        if needed:
            found=discover_reports(needed,fetch_news,pause)
            for d, report in found.items():rowmap[d].update(report)
            missing=sorted(needed-set(found))
            if missing:
                status.update(status="PENDING",error="ドバイ夜間引け未確認: "+", ".join(missing))
            else:
                status.update(status="UPDATED",last_success_at=status["last_attempt_at"])
        else:
            status.update(status="UPDATED" if newdates else "NO_NEW_DATA",last_success_at=status["last_attempt_at"])
    except Exception as e:
        status.update(status="ERROR",error=str(e)[:300])
    rows=sorted(rowmap.values(),key=lambda r:r["date"])
    # Retain valid TFX rows on news failure, but leave missing Dubai prices explicit.
    merged={**payload,**status,"rows":rows,"data_date":max(r["date"] for r in rows if r["dubai_close"] is not None),"latest_wti_date":rows[-1]["date"]}
    validate_seed(merged)
    atomic(path,json_text(merged))
    print(json.dumps({k:merged[k] for k in ("status","data_date","latest_wti_date","error")},ensure_ascii=False))
    return 1 if status["status"]=="ERROR" else 0

if __name__=="__main__":
    sys.exit(run())
