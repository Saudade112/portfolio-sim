# -*- coding: utf-8 -*-
"""
把 template.html（依赖 portfolio-data.js）与最新数据合并，
生成可独立打开的 index.html（单文件，供 GitHub Pages 使用）。

用法：python build.py
"""
import io
import os

BASE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(BASE, "template.html")
DATA = os.path.join(BASE, "portfolio-data.js")
OUT = os.path.join(BASE, "index.html")

MARK = '<script src="portfolio-data.js"></script>'


def main():
    with io.open(TEMPLATE, encoding="utf-8") as f:
        html = f.read()
    with io.open(DATA, encoding="utf-8") as f:
        data = f.read().strip()

    if MARK not in html:
        raise SystemExit("template.html 里找不到 %s" % MARK)

    html = html.replace(MARK, "<script>\n" + data + "\n</script>", 1)

    # 单文件版里，指向独立报告页的相对链接会失效，替换成说明
    html = html.replace(
        '<a href="建仓报告_20261127.html" target="_blank">打开独立打印版 →</a>',
        '<span style="color:#8a9099">（单文件版，无独立打印页）</span>',
    )
    html = html.replace(
        '<a href="建仓报告_20261127.html">像基金经理一样解释这笔建仓（2026-11-27）</a>',
        '像基金经理一样解释这笔建仓（见「建仓报告」Tab）',
    )

    with io.open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write(html)

    print("[OK] built index.html  %.1f KB" % (len(html) / 1024.0))


if __name__ == "__main__":
    main()
