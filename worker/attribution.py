"""Closed-trade attribution for the pinned V112 H30 engine."""
import csv, hashlib, math, re
from collections import defaultdict
from statistics import mean

RESULT="results/E000/fresh_start_live_parity_20260921_h30_results"

def read(p):
    with p.open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))

def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def check(ok):
    if not ok:
        raise ValueError("evidence_mismatch")

def baseline(stage,root):
    expected={x["file"]:x["sha256_S6"] for x in read(stage/"reports/E000_files.csv")}
    check(len(expected)==17 and expected=={p.name:digest(p) for p in (root/RESULT).glob("*.csv")})
    return expected

def metrics(folder):
    s,=read(folder/"fresh_start_summary.csv")
    return {k:float(s[k]) for k in "initial_capital final_wealth profit total_return_pct max_drawdown_pct sharpe".split()}

def analyze(stage,folder):
    def rows(name):
        return read(folder/("candidate_"+name+".csv"))
    entries={(r["symbol"],r["trade_date"]):r for r in rows("v112_entries") if r["symbol"]}
    daily={r["date"]:r for r in rows("v112_equity")}
    curve=rows("h30_wealth")
    m=metrics(folder)
    check(len(daily)==len(curve)==49 and list(daily)==[r["date"] for r in curve])
    wealth=[float(r["total_wealth"]) for r in curve]
    dd=min(v/max(wealth[:i+1])-1 for i,v in enumerate(wealth))*100
    check(abs(dd-m["max_drawdown_pct"])<1e-7 and abs(wealth[-1]-m["final_wealth"])<1e-7)
    trades=[]
    groups={k:defaultdict(list) for k in ["reason","symbol","risk_state","breadth","rank","exit_date"]}
    streak=longest=0
    for t in sorted(rows("v112_trades"),key=lambda r:r["exit_date"]):
        sym,a,b=t["symbol"],t["entry_date"],t["exit_date"]
        check(re.fullmatch(r"[A-Z][A-Z0-9.-]{0,12}",sym) and a<b and t["exit_execution_source"]=="DAILY_OPEN_SLIPPAGE")
        e=entries.pop((sym,a))
        check(e["signal_date"]<a and e["entry_execution_source"]=="DAILY_OPEN_SLIPPAGE")
        prices=read(stage/"data/momentum_rs_top5_v12_broad_discovery_results/cache"/(sym+".csv"))
        bars=[r for r in prices if a<=r["Date"]<b]
        check([r["Date"] for r in bars]==[d for d in daily if a<=d<b])
        x,y,p=map(float,[t["entry_price"],t["exit_price"],t["pnl"]])
        hi=max([x,y]+[float(r["high"]) for r in bars])
        lo=min([x,y]+[float(r["low"]) for r in bars])
        row=dict(symbol=sym,signal=e["signal_date"],entry=a,exit_date=b,rank=e["rank"],
                 momentum=e["momentum"],rs=e["rs"],risk_state=e["risk_state"],breadth=e["strong_breadth"],
                 entry_price=x,exit_price=y,pnl=p,reason=t["reason"],mfe_pct=100*(hi/x-1),mae_pct=100*(lo/x-1))
        trades.append(row)
        for k,g in groups.items():
            g[row[k]].append(p)
        streak=streak+1 if p<0 else 0
        longest=max(streak,longest)
    check(not entries and trades and int(float(list(daily.values())[-1]["positions"]))==0)
    pnl=sum(t["pnl"] for t in trades)
    check(abs(pnl-m["profit"])<1e-6 and abs(pnl+m["initial_capital"]-wealth[-1])<1e-6)
    grouped={k:[dict(key=v,n=len(ps),losses=sum(x<0 for x in ps),pnl=sum(ps))
                for v,ps in sorted(g.items(),key=lambda kv:sum(kv[1]))] for k,g in groups.items()}
    i=len(curve)-1
    while i and wealth[i-1]==wealth[-1]:
        i-=1
    losses=[r for r in trades if r["pnl"]<0]
    stats=dict(count=len(trades),wins=sum(t["pnl"]>0 for t in trades),losses=len(losses),
               pnl=pnl,longest_loss_streak=longest,flat_from=curve[i]["date"],flat_sessions=len(curve)-i,
               flat_zero_positions=all(float(daily[r["date"]]["positions"])==0 for r in curve[i:]),
               symbols=len(grouped["symbol"]),top3_gross_loss_share=sum(sorted([-r["pnl"] for r in losses],reverse=True)[:3])/sum(-r["pnl"] for r in losses) if losses else 0,
               mean_loss_mfe_pct=mean(r["mfe_pct"] for r in losses) if losses else None,
               mean_loss_mae_pct=mean(r["mae_pct"] for r in losses) if losses else None)
    worst=grouped["reason"][0]
    note=dict(conclusion=f'{len(trades)} 笔平仓，{len(losses)} 笔亏损，净损益 {pnl:.2f}。最低损益退出组 {worst["key"]} 合计 {worst["pnl"]:.2f}。',
              failure_reason="退出分组仅描述损益分布。市场状态与入场质量的因果作用尚未验证。",
              cause_status="hypothesis",next_step="用独立时期检验退出分组与入场风险状态的关系，保留全部失败结果。")
    return dict(metrics=m,stats=stats,groups=grouped,trades=trades,memory=note)

def markdown(eid,r):
    s=r["stats"]
    lines=[f"# {eid} · V112 H30 研究报告","",*r["memory"].values(),"",
           "## 与冻结基准 E000 对比","","指标 | E000 | 实验 | 差值","---|---:|---:|---:"]
    for k,v in r["metrics"].items():
        lines.append(f'{k} | {r["baseline"][k]:.6f} | {v:.6f} | {r["delta"][k]:+.6f}')
    lines+=["","## 交易与尾段持仓","",*[f"- {k} = {v}" for k,v in s.items()],
            "","按平仓日期排序，同日沿用 CSV 顺序。前三笔亏损占比以全部亏损绝对额为分母。日线浮盈浮亏包含成交价与入场日至退出前日高低价，未计费用，无法还原逐笔路径。收益率与回撤差值单位为百分点。仅限样本内研究。"]
    for k,items in r["groups"].items():
        lines+=["",f"## {k}","","分组 | 笔数 | 亏损笔数 | 净损益","---|---:|---:|---:"]
        lines.extend(f'{x["key"]} | {x["n"]} | {x["losses"]} | {x["pnl"]:.2f}' for x in items)
    lines+=["","## 逐笔归因",""," | ".join(r["trades"][0])," | ".join(["---"]*len(r["trades"][0]))]
    lines.extend(" | ".join(f"{v:.4f}" if isinstance(v,float) else str(v) for v in t.values()) for t in r["trades"])
    return "\n".join(lines)+"\n"

