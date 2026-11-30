# -*- coding: utf-8 -*-
"""
模拟组合 · 一键更新脚本
------------------------------------------------
读取 positions.json（持仓与现金），拉取最新行情，
重算市值 / 今日盈亏 / 累计盈亏 / 权重，写入 portfolio-data.js，
并把当日净值追加到 nav_history.csv。

行情源：腾讯（qt.gtimg.cn，一次请求批量取）优先，失败时回退东方财富。
这样在 GitHub Actions 的海外机房也能跑，避免单一接口 502。

用法：双击 更新.bat，或在本目录执行  python update.py
"""
import csv
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
CN = timezone(timedelta(hours=8))

POS_FILE = os.path.join(BASE, "positions.json")
DATA_FILE = os.path.join(BASE, "portfolio-data.js")
NAV_FILE = os.path.join(BASE, "nav_history.csv")

# (代码, 名称, 腾讯符号, 东财 secid)
BENCHMARKS = [
    ("000001", "上证指数", "sh000001", "1.000001"),
    ("000300", "沪深300", "sh000300", "1.000300"),
    ("399006", "创业板指", "sz399006", "0.399006"),
    ("000688", "科创50", "sh000688", "1.000688"),
]

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"


def tencent_symbol(code):
    """ETF/股票代码 -> 腾讯符号。沪市 5/6/9 开头，其余深市。"""
    return ("sh" if code[0] in "569" else "sz") + code


def http_get(url, headers, timeout=15):
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def fetch_tencent(items, retries=4):
    """items: [(code, tencent_symbol, eastmoney_secid), ...]"""
    codes = [c for c, _, _ in items]
    url = "https://qt.gtimg.cn/q=" + ",".join(s for _, s, _ in items)
    headers = {"User-Agent": UA, "Referer": "https://gu.qq.com/"}
    last_err = None
    for attempt in range(retries):
        try:
            raw = http_get(url, headers)
            text = raw.decode("gbk", errors="replace")
            out = {}
            for seg in text.split(";"):
                seg = seg.strip()
                if not seg or "=" not in seg:
                    continue
                body = seg.split("=", 1)[1].strip().strip('"')
                f = body.split("~")
                if len(f) < 33:
                    continue
                code = f[2]
                if code not in codes:
                    continue
                try:
                    px = float(f[3])
                    prev = float(f[4])
                    chg = float(f[32])
                except (ValueError, TypeError):
                    continue
                if px <= 0 or prev <= 0:
                    continue
                out[code] = {
                    "name": f[1],
                    "px": px,
                    "prev": prev,
                    "chg": chg,
                    "time": f[30] if len(f) > 30 else "",
                }
            missing = [c for c in codes if c not in out]
            if missing:
                raise RuntimeError("缺少 " + ",".join(missing))
            return out
        except Exception as e:  # noqa: BLE001
            last_err = e
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError("腾讯行情失败：%s" % last_err)


def fetch_eastmoney(secid, retries=3):
    url = (
        "https://push2.eastmoney.com/api/qt/stock/get?secid=%s"
        "&fields=f43,f57,f58,f59,f60,f86,f170" % secid
    )
    headers = {"User-Agent": UA, "Referer": "https://quote.eastmoney.com/"}
    last_err = None
    for attempt in range(retries):
        try:
            obj = json.loads(http_get(url, headers, timeout=12).decode("utf-8"))
            d = obj.get("data")
            if not d or d.get("f43") in (None, "-", 0):
                raise ValueError("行情为空")
            scale = 10 ** int(d["f59"])
            ts = d.get("f86")
            tstr = ""
            if ts:
                tstr = datetime.fromtimestamp(int(ts), CN).strftime("%Y%m%d%H%M%S")
            return {
                "name": d.get("f58", ""),
                "px": d["f43"] / scale,
                "prev": d["f60"] / scale,
                "chg": float(d.get("f170") or 0) / 100.0,
                "time": tstr,
            }
        except Exception as e:  # noqa: BLE001
            last_err = e
            time.sleep(1.0 * (attempt + 1))
    raise RuntimeError("东财 %s 失败：%s" % (secid, last_err))


def get_quotes(items):
    """先试腾讯批量；失败则逐个回退东财。"""
    try:
        return fetch_tencent(items)
    except Exception as e:  # noqa: BLE001
        print("  [WARN] 腾讯行情不可用，回退东财：%s" % e)
    return {code: fetch_eastmoney(secid) for code, _, secid in items}


def load_positions():
    with open(POS_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def read_nav():
    rows = {}
    if os.path.exists(NAV_FILE):
        with open(NAV_FILE, "r", encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                if r.get("date"):
                    rows[r["date"]] = r
    return rows


def write_nav(rows):
    cols = ["date", "total", "nav", "today_pnl", "total_pnl", "cash", "market_value"]
    with open(NAV_FILE, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for d in sorted(rows):
            w.writerow({k: rows[d].get(k, "") for k in cols})


def main():
    pos = load_positions()
    capital = float(pos["capital"])
    cash = float(pos["cash"])

    items = []
    for h in pos["holdings"]:
        code = h["code"]
        secid = ("1." if code[0] in "569" else "0.") + code
        items.append((code, tencent_symbol(code), secid))

    quotes = get_quotes(items)

    asof = None
    for q in quotes.values():
        t = q.get("time") or ""
        if len(t) >= 8:
            d = t[:8]
            if asof is None or d > asof:
                asof = d
    if asof:
        asof = "%s-%s-%s" % (asof[:4], asof[4:6], asof[6:8])
    else:
        asof = datetime.now(CN).strftime("%Y-%m-%d")

    holdings = []
    mv_total = 0.0
    today_total = 0.0
    for h in pos["holdings"]:
        q = quotes[h["code"]]
        px = q["px"]
        prev = q["prev"]
        chg = q["chg"]
        qty = int(h["qty"])
        cost = float(h["cost"])
        mv = qty * px
        pnl = qty * (px - cost)
        if h.get("buyDate") == asof:
            day_pnl = 0.0
        else:
            day_pnl = qty * (px - prev)
        mv_total += mv
        today_total += day_pnl
        holdings.append(
            {
                "code": h["code"],
                "name": h.get("name") or q.get("name", ""),
                "cls": h.get("cls", "其他"),
                "role": h.get("role", ""),
                "qty": qty,
                "cost": round(cost, 4),
                "px": round(px, 4),
                "prev": round(prev, 4),
                "chg": round(chg, 2),
                "mv": round(mv, 2),
                "pnl": round(pnl, 2),
                "pnlPct": round((px / cost - 1) * 100, 2) if cost else 0.0,
                "weight": 0.0,
                "todayPnl": round(day_pnl, 2),
                "buyDate": h.get("buyDate", ""),
            }
        )

    total = mv_total + cash
    for h in holdings:
        h["weight"] = round(h["mv"] / total * 100, 2)

    bench_items = [(c, n, ts, es) for c, n, ts, es in BENCHMARKS]
    bench_quotes = get_quotes([(c, ts, es) for c, _, ts, es in bench_items])
    benches = []
    for code, name, _, _ in bench_items:
        q = bench_quotes[code]
        benches.append(
            {
                "code": code,
                "name": name,
                "px": round(q["px"], 2),
                "chg": round(q["chg"], 2),
            }
        )

    total_pnl = total - capital
    nav = total / capital if capital else 0.0

    rows = read_nav()
    rows[asof] = {
        "date": asof,
        "total": "%.2f" % total,
        "nav": "%.6f" % nav,
        "today_pnl": "%.2f" % today_total,
        "total_pnl": "%.2f" % total_pnl,
        "cash": "%.2f" % cash,
        "market_value": "%.2f" % mv_total,
    }
    write_nav(rows)

    hist = []
    for d in sorted(rows)[-120:]:
        r = rows[d]
        hist.append(
            {
                "date": r["date"],
                "total": float(r["total"]),
                "nav": float(r["nav"]),
                "todayPnl": float(r["today_pnl"]),
                "totalPnl": float(r["total_pnl"]),
            }
        )

    pf = {
        "asOf": asof,
        "updatedAt": datetime.now(CN).strftime("%Y-%m-%d %H:%M"),
        "capital": capital,
        "cash": round(cash, 2),
        "marketValue": round(mv_total, 2),
        "total": round(total, 2),
        "todayPnl": round(today_total, 2),
        "totalPnl": round(total_pnl, 2),
        "nav": round(nav, 6),
        "holdings": holdings,
        "benchmarks": benches,
        "trades": pos.get("trades", []),
        "decisions": pos.get("decisions", []),
        "navHistory": hist,
    }

    with open(DATA_FILE, "w", encoding="utf-8", newline="\n") as f:
        f.write("window.PF = " + json.dumps(pf, ensure_ascii=False, indent=1) + ";\n")

    print("")
    print("  [OK] 数据日期 %s   更新于 %s" % (asof, pf["updatedAt"]))
    print("  " + "-" * 54)
    print("  总资产   %14s   净值 %.6f" % ("{:,.2f}".format(total), nav))
    print("  今日盈亏 %14s   累计 %s (%.2f%%)"
          % ("{:,.2f}".format(today_total), "{:,.2f}".format(total_pnl),
             total_pnl / capital * 100))
    print("  持仓市值 %14s   仓位 %.2f%%"
          % ("{:,.2f}".format(mv_total), mv_total / total * 100))
    print("  可用现金 %14s" % "{:,.2f}".format(cash))
    print("  " + "-" * 54)
    for h in sorted(holdings, key=lambda x: -x["mv"]):
        print("  %-6s %-14s 现价 %8.3f  今日 %+8.2f  累计 %+10.2f  权重 %5.2f%%"
              % (h["code"], h["name"], h["px"], h["todayPnl"], h["pnl"], h["weight"]))
    print("")
    print("  已写入 portfolio-data.js 与 nav_history.csv")
    print("  刷新 index.html 即可查看。")
    print("")


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    try:
        main()
    except Exception as e:  # noqa: BLE001
        print("")
        print("  [ERROR] " + str(e))
        print("  数据未更新，原有文件保持不变。")
        sys.exit(1)
