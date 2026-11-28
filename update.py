# -*- coding: utf-8 -*-
"""
模拟组合 · 一键更新脚本
------------------------------------------------
读取 positions.json（持仓与现金），从东方财富拉取最新行情，
重算市值 / 今日盈亏 / 累计盈亏 / 权重，写入 portfolio-data.js，
并把当日净值追加到 nav_history.csv。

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

BENCHMARKS = [
    ("000001", "上证指数", "1.000001"),
    ("000300", "沪深300", "1.000300"),
    ("399006", "创业板指", "0.399006"),
    ("000688", "科创50", "1.000688"),
]

FIELDS = "f43,f57,f58,f59,f60,f86,f170"


def secid_of(code):
    """股票/ETF 代码 -> 东财 secid。沪市 5/6/9 开头，其余深市。"""
    return ("1." if code[0] in "569" else "0.") + code


def fetch(secid, retries=3):
    url = (
        "https://push2.eastmoney.com/api/qt/stock/get?secid=%s&fields=%s"
        % (secid, FIELDS)
    )
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "https://quote.eastmoney.com/",
        "Accept": "application/json,text/plain,*/*",
    }
    last_err = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=12) as resp:
                obj = json.loads(resp.read().decode("utf-8"))
            data = obj.get("data")
            if not data or data.get("f43") in (None, "-", 0):
                raise ValueError("行情为空（可能停牌或代码有误）")
            return data
        except Exception as e:  # noqa: BLE001
            last_err = e
            time.sleep(0.8)
    raise RuntimeError("拉取 %s 失败：%s" % (secid, last_err))


def price(d, key="f43"):
    return d[key] / (10 ** int(d["f59"]))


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

    quotes = {}
    asof = None
    for h in pos["holdings"]:
        d = fetch(secid_of(h["code"]))
        quotes[h["code"]] = d
        if asof is None and d.get("f86"):
            asof = datetime.fromtimestamp(int(d["f86"]), CN).strftime("%Y-%m-%d")

    if asof is None:
        asof = datetime.now(CN).strftime("%Y-%m-%d")

    holdings = []
    mv_total = 0.0
    today_total = 0.0
    for h in pos["holdings"]:
        d = quotes[h["code"]]
        px = price(d, "f43")
        prev = price(d, "f60")
        chg = float(d.get("f170") or 0) / 100.0
        qty = int(h["qty"])
        cost = float(h["cost"])
        mv = qty * px
        pnl = qty * (px - cost)
        # 建仓当日按收盘价成交，不产生当日盈亏；之后按前收计算
        if h.get("buyDate") == asof:
            day_pnl = 0.0
        else:
            day_pnl = qty * (px - prev)
        mv_total += mv
        today_total += day_pnl
        holdings.append(
            {
                "code": h["code"],
                "name": h.get("name") or d.get("f58"),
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
                "weight": 0.0,  # 稍后填
                "todayPnl": round(day_pnl, 2),
                "buyDate": h.get("buyDate", ""),
            }
        )

    total = mv_total + cash
    for h in holdings:
        h["weight"] = round(h["mv"] / total * 100, 2)

    benches = []
    for code, name, sid in BENCHMARKS:
        d = fetch(sid)
        benches.append(
            {
                "code": code,
                "name": name,
                "px": round(price(d, "f43"), 2),
                "chg": round(float(d.get("f170") or 0) / 100.0, 2),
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
