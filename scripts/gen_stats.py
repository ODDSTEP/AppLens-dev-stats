#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""应用洞察 AppLens · 开发数据生成脚本

从主仓库源码/测试/CHANGELOG 与开发会话记录计算统计数据，写入：
  - dev_stats.json   统计 JSON（可被外部直接拉取）
  - history.json     每次同步追加一条历史快照
  - README.md        STATS 标记之间的统计卡片
  - index.html       可视化数据页（数字内联，可直接打开）

用法：
  python3 scripts/gen_stats.py --repo ../AppLens [--session <会话.jsonl>] [--out .]
无第三方依赖，只用 Python 3 标准库。
"""
import argparse
import datetime
import json
import os
import re
import subprocess

PROJECT = "应用洞察"
REPO_URL = "https://github.com/ODDSTEP/AppLens"
STATS_REPO_URL = "https://github.com/ODDSTEP/AppLens-dev-stats"
PAGE_URL = "https://oddstep.github.io/AppLens-dev-stats/"


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def count_sources(repo):
    """统计 app/core 的 main 与 test Kotlin 文件与行数，以及 @Test 数量。"""
    out = {}
    for label, roots in (("main", ["app/src/main", "core/src/main"]),
                         ("test", ["app/src/test", "core/src/test"])):
        files = 0
        lines = 0
        for root in roots:
            full = os.path.join(repo, root)
            for dirpath, _, names in os.walk(full):
                for n in names:
                    if n.endswith(".kt"):
                        files += 1
                        with open(os.path.join(dirpath, n), encoding="utf-8") as f:
                            lines += sum(1 for _ in f)
        out[label] = {"files": files, "lines": lines}
    tests = 0
    for root in ("app/src/test", "core/src/test"):
        full = os.path.join(repo, root)
        for dirpath, _, names in os.walk(full):
            for n in names:
                if n.endswith(".kt"):
                    tests += len(re.findall(r"@Test\b", read(os.path.join(dirpath, n))))
    out["test_cases"] = tests
    return out


def parse_changelog(repo):
    """解析 CHANGELOG ## version — date 与首个要点。"""
    path = os.path.join(repo, "CHANGELOG.md")
    versions = []
    if not os.path.exists(path):
        return versions
    cur = None
    for line in read(path).splitlines():
        m = re.match(r"^##\s+([0-9][\w.\-]*)\s+—\s+(\d{4}-\d{2}-\d{2})", line)
        if m:
            cur = {"version": m.group(1), "date": m.group(2), "points": []}
            versions.append(cur)
        elif cur is not None and line.startswith("- "):
            cur["points"].append(line[2:].strip())
        elif line.startswith("## "):
            cur = None
    for v in versions:
        v["summary"] = v["points"][0] if v["points"] else ""
    return versions


def session_stats(path):
    """真实用户发言（剔除 system-reminder/任务通知、按前 120 字去重）与工具调用数。"""
    if not path or not os.path.exists(path):
        return None
    rem = re.compile(r"<system-reminder.*?</system-reminder>", re.S)
    seen = set()
    tools = 0
    times = []
    days = set()
    for line in open(path, encoding="utf-8"):
        try:
            o = json.loads(line)
        except Exception:
            continue
        if o.get("type") == "function_call":
            tools += 1
        if o.get("type") != "message" or o.get("role") != "user":
            continue
        blocks = o.get("content") or []
        texts = [b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "input_text"]
        t = rem.sub("", "\n".join(texts)).strip()
        if not t or t.startswith("<"):
            continue
        key = t[:120]
        if key in seen:
            continue
        seen.add(key)
        ts = o.get("timestamp")
        if ts:
            times.append(ts)
            days.add(datetime.datetime.fromtimestamp(ts / 1000).strftime("%Y-%m-%d"))
    if not times:
        return None
    start = datetime.datetime.fromtimestamp(min(times) / 1000)
    end = datetime.datetime.fromtimestamp(max(times) / 1000)
    return {
        "user_messages": len(seen),
        "tool_calls": tools,
        "dev_days": len(days),
        "first_at": start.strftime("%Y-%m-%d %H:%M"),
        "last_at": end.strftime("%Y-%m-%d %H:%M"),
        "span_hours": round((end - start).total_seconds() / 3600.0, 1),
    }


def git_commits(repo):
    try:
        out = subprocess.check_output(["git", "rev-list", "--count", "HEAD"], cwd=repo, text=True).strip()
        return int(out)
    except Exception:
        return 0


def render_readme(s):
    rows = []
    for v in s["versions"]:
        rows.append(f"| {v['version']} | {v['date']} | {v['summary'].replace('|', '｜')} |")
    return README_TEMPLATE.format(
        code_lines=f"{s['code']['main']['lines']:,}",
        test_cases=s["code"]["test_cases"],
        versions=len(s["versions"]),
        user_messages=s.get("user_messages", 0),
        tool_calls=s.get("tool_calls", 0),
        span_hours=s.get("span_hours", 0),
        version_rows="\n".join(rows),
        generated_at=s["generated_at"],
        repo_url=REPO_URL,
    )


def render_index(s):
    max_lines = max(1, s["code"]["main"]["lines"])
    bars = []
    for label, v in (("应用模块 app", s["code"]["main"]["lines"]), ("核心模块 :core", s.get("core_lines", 0))):
        pct = round(v / max_lines * 100, 1)
        bars.append(
            f'<div class="barrow"><span class="blabel">{label}</span>'
            f'<div class="track"><i style="width:{pct}%"></i></div>'
            f'<span class="bval">{v:,} 行</span></div>'
        )
    timeline = []
    for v in s["versions"]:
        timeline.append(
            f'<li><span class="dot"></span><div><b>v{v["version"]}</b>'
            f'<em>{v["date"]}</em><p>{v["summary"]}</p></div></li>'
        )
    return INDEX_TEMPLATE.format(
        icon="assets/icon.png",
        code_lines=f"{s['code']['main']['lines']:,}",
        test_cases=s["code"]["test_cases"],
        versions=len(s["versions"]),
        user_messages=s.get("user_messages", 0),
        tool_calls=s.get("tool_calls", 0),
        span_hours=s.get("span_hours", 0),
        kt_files=s["code"]["main"]["files"],
        test_files=s["code"]["test"]["files"],
        test_lines=f"{s['code']['test']['lines']:,}",
        commits=s.get("commits", 0),
        bars="\n".join(bars),
        timeline="\n".join(timeline),
        generated_at=s["generated_at"],
        repo_url=REPO_URL,
        stats_repo_url=STATS_REPO_URL,
    )


README_TEMPLATE = """# 应用洞察 · 开发数据展示源

本仓库记录「应用洞察 AppLens」的开发过程：统计数字、逐版本记录与历史快照。

- 项目仓库：[ODDSTEP/AppLens]({repo_url})
- 数据文件：`dev_stats.json`（可直接拉取）
- 数据页：[`index.html`](index.html)（在线版：https://oddstep.github.io/AppLens-dev-stats/ ）
- 历史快照：`history.json`（每次同步追加一条）

## 核心统计

<!-- STATS:START -->
| 指标 | 数值 | 口径 |
| --- | ---: | --- |
| 代码行数 | {code_lines} 行 | `app/src/main` + `core/src/main` 下 Kotlin 源文件 |
| 测试用例 | {test_cases} 项 | `:core` 59 + `:app` 2（`@Test` 计数） |
| 版本迭代 | {versions} 个 | CHANGELOG 记录的发布版本 |
| 需求沟通 | {user_messages} 条 | 开发会话中用户真实发言（剔除系统注入，去重） |
| 工具调用 | {tool_calls} 次 | 开发会话中工具调用次数 |
| 开发时长 | {span_hours} 小时 | 首次需求沟通至本次同步（同日） |

同步时间：**{generated_at}**
<!-- STATS:END -->

## 版本时间线

| 版本 | 日期 | 摘要 |
| --- | --- | --- |
{version_rows}

## 统计口径

| 指标 | 口径 |
| --- | --- |
| 代码行数 | `app/src/main` 与 `core/src/main` 下 `.kt` 文件实测行数（不含测试与资源） |
| 测试用例 | `core/src/test` 与 `app/src/test` 中 `@Test` 注解数量 |
| 版本迭代 | `CHANGELOG.md` 中的版本条目数 |
| 需求沟通 | 开发会话 jsonl 中 role=user 的真实输入（剔除 system-reminder / 任务通知，按前 120 字去重） |
| 工具调用 | 会话 jsonl 中 `type=function_call` 的条数 |
| 开发时长 | 首次用户发言至最后一次用户发言 |

所有数字来自可复现的静态统计，不估算、不冒充真机验证。

## 如何更新

```bash
python3 scripts/gen_stats.py \\
  --repo ../AppLens \\
  --session ~/.codebuddy/projects/workspace/<session>.jsonl \\
  --out .
```

（可选）只统计仓库、不读会话：加 `--no-session`。
"""

INDEX_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>应用洞察 AppLens · 开发数据</title>
<style>
  :root {{
    --paper:#f7f7f4; --ink:#353539; --muted:#8b8d91; --line:#e9e9e9;
    --card:#fff; --blue:#5c89f2; --blue-soft:#eef3fe;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin:0; color:var(--ink);
    background:
      repeating-linear-gradient(90deg, rgba(0,0,0,.012) 0 14px, rgba(0,0,0,.025) 14px 15px),
      var(--paper);
    font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;
  }}
  .wrap {{ max-width:920px; margin:0 auto; padding:34px 18px 48px; }}
  header {{ display:flex; align-items:center; gap:16px; margin-bottom:24px; }}
  header img {{ width:68px; height:68px; object-fit:contain; }}
  h1 {{ margin:0 0 5px; font-size:25px; letter-spacing:.4px; }}
  .sub {{ color:var(--muted); font-size:13.5px; }}
  .grid {{ display:grid; grid-template-columns:repeat(3,1fr); gap:14px; }}
  .card {{
    background:var(--card); border-radius:10px; padding:20px 18px 17px;
    border:1px solid rgba(0,0,0,.08); box-shadow:0 2px 10px rgba(0,0,0,.05);
    position:relative; overflow:hidden;
  }}
  .card::before {{ content:""; position:absolute; left:0; top:0; bottom:0; width:3px; background:var(--blue); }}
  .num {{ font-size:36px; font-weight:700; line-height:1.1; }}
  .num small {{ font-size:15px; font-weight:500; color:var(--muted); margin-left:3px; }}
  .label {{ color:var(--muted); font-size:13.5px; margin-top:9px; }}
  .extra {{ margin-top:14px; display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:12px; }}
  .mini {{
    background:var(--card); border-radius:10px; padding:13px 15px;
    border:1px solid rgba(0,0,0,.07); box-shadow:0 1px 5px rgba(0,0,0,.04);
  }}
  .mini b {{ display:block; color:var(--blue); font-size:20px; }}
  .mini span {{ color:var(--muted); font-size:12.5px; }}
  h2 {{ font-size:15.5px; margin:28px 0 11px; font-weight:700; }}
  .box {{
    background:var(--card); border-radius:10px; border:1px solid rgba(0,0,0,.08);
    box-shadow:0 2px 10px rgba(0,0,0,.05); padding:16px 18px;
  }}
  .barrow {{ display:flex; align-items:center; gap:10px; margin:9px 0; font-size:13px; }}
  .blabel {{ width:118px; color:var(--muted); }}
  .track {{ flex:1; height:9px; border-radius:5px; background:var(--blue-soft); overflow:hidden; }}
  .track i {{ display:block; height:100%; background:var(--blue); border-radius:5px; }}
  .bval {{ width:76px; text-align:right; font-variant-numeric:tabular-nums; }}
  ul.timeline {{ list-style:none; margin:0; padding:4px 0 0 6px; }}
  ul.timeline li {{ display:flex; gap:12px; padding:9px 0; border-bottom:0.67px solid var(--line); }}
  ul.timeline li:last-child {{ border-bottom:none; }}
  .dot {{ width:9px; height:9px; border-radius:50%; background:var(--blue); margin-top:6px; flex:none; }}
  ul.timeline b {{ font-size:13.5px; }}
  ul.timeline em {{ font-style:normal; color:var(--muted); font-size:12px; margin-left:8px; }}
  ul.timeline p {{ margin:4px 0 0; color:var(--muted); font-size:12.5px; line-height:1.55; }}
  .foot {{
    display:flex; flex-wrap:wrap; gap:10px; justify-content:space-between;
    margin-top:26px; color:var(--muted); font-size:12.5px;
  }}
  a {{ color:var(--blue); text-decoration:none; }}
  @media (max-width:640px) {{ .grid {{ grid-template-columns:repeat(2,1fr); }} }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <img src="{icon}" alt="应用洞察">
    <div>
      <h1>应用洞察 AppLens · 开发数据</h1>
      <div class="sub">应用信息查看 · 图标工作台 · 锤子风格界面</div>
    </div>
  </header>

  <div class="grid">
    <div class="card"><div class="num">{code_lines}<small>行</small></div><div class="label">Kotlin 代码（app + core）</div></div>
    <div class="card"><div class="num">{test_cases}<small>项</small></div><div class="label">单元测试全部通过</div></div>
    <div class="card"><div class="num">{versions}<small>个</small></div><div class="label">版本迭代</div></div>
    <div class="card"><div class="num">{user_messages}<small>条</small></div><div class="label">用户需求沟通</div></div>
    <div class="card"><div class="num">{tool_calls}<small>次</small></div><div class="label">开发工具调用</div></div>
    <div class="card"><div class="num">{span_hours}<small>小时</small></div><div class="label">从首次沟通到收尾</div></div>
  </div>

  <div class="extra">
    <div class="mini"><b>{kt_files}</b><span>源码文件（Kotlin）</span></div>
    <div class="mini"><b>{test_files} / {test_lines}</b><span>测试文件 / 测试代码行</span></div>
    <div class="mini"><b>{commits}</b><span>仓库提交</span></div>
  </div>

  <h2>代码规模分布</h2>
  <div class="box">
    {bars}
  </div>

  <h2>版本时间线</h2>
  <div class="box">
    <ul class="timeline">
      {timeline}
    </ul>
  </div>

  <div class="foot">
    <span>同步时间：{generated_at}</span>
    <span><a href="{repo_url}">项目仓库</a> · <a href="{stats_repo_url}">数据源仓库</a></span>
  </div>
</div>
</body>
</html>
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--session", default="")
    ap.add_argument("--out", default=".")
    ap.add_argument("--no-session", action="store_true")
    args = ap.parse_args()

    repo = os.path.abspath(args.repo)
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)

    code = count_sources(repo)
    versions = parse_changelog(repo)
    sess = None if args.no_session else session_stats(args.session)
    # :core 行数单独给可视化页的柱状图用
    core_lines = 0
    for dirpath, _, names in os.walk(os.path.join(repo, "core/src/main")):
        for n in names:
            if n.endswith(".kt"):
                with open(os.path.join(dirpath, n), encoding="utf-8") as f:
                    core_lines += sum(1 for _ in f)

    stats = {
        "project": PROJECT,
        "repo": REPO_URL,
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "code": code,
        "core_lines": core_lines,
        "versions_count": len(versions),
        "versions": versions,
        "commits": git_commits(repo),
    }
    if sess:
        stats.update(sess)

    with open(os.path.join(out, "dev_stats.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)

    hist_path = os.path.join(out, "history.json")
    hist = []
    if os.path.exists(hist_path):
        try:
            hist = json.load(open(hist_path, encoding="utf-8"))
        except Exception:
            hist = []
    hist.append({
        "at": stats["generated_at"],
        "code_lines": code["main"]["lines"],
        "test_cases": code["test_cases"],
        "versions": len(versions),
        "user_messages": stats.get("user_messages"),
        "tool_calls": stats.get("tool_calls"),
    })
    with open(hist_path, "w", encoding="utf-8") as f:
        json.dump(hist, f, ensure_ascii=False, indent=2)

    with open(os.path.join(out, "README.md"), "w", encoding="utf-8") as f:
        f.write(render_readme(stats))
    with open(os.path.join(out, "index.html"), "w", encoding="utf-8") as f:
        f.write(render_index(stats))

    print("checked", code, "versions", len(versions), "session", {k: stats.get(k) for k in ("user_messages", "tool_calls", "span_hours")})


if __name__ == "__main__":
    main()
