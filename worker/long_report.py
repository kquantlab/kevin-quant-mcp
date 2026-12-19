"""H30 and V112 are two different ledgers. Do not conflate their PnL."""
from collections import Counter,defaultdict
from statistics import mean
import json,math
import attribution as a
import history as h

def instrument(stage):
    # Insert observations only in the pinned, disposable copy of the entry sizing branch.
    engine=stage/"baseline/V112_H30/v43_candidate_v112_h30_fresh_start_live_parity_v5.py"
    lines=engine.read_text(encoding="utf8").splitlines(True)
    for n,reason in [(20446,"'cash' if actual_cost > cash + 1e-9 else 'exposure_room'"),(20429,"'integer_lot'")]:
        a.check(lines[n-1].strip()=="if shares <= 0:" and lines[n].strip()=="continue")
        lines.insert(n,'                    with (RESULT_DIR / "skips.jsonl").open("a",encoding="utf8") as _audit:\n'
                      '                        _audit.write(__import__("json").dumps([str(trade_date)[:10],str(item["symbol"]),'+reason+'])+"\\n")\n')
    engine.write_text("".join(lines),encoding="utf8")
    return a.digest(engine)

def number(x):
    try:v=float(x)
    except (ValueError,TypeError):return None
    return v if math.isfinite(v) else None

def near(x,y):
    a.check(math.isclose(x,y,abs_tol=1e-5,rel_tol=1e-9))

def summarize(stage,folder,spec):
    def read(name):
        p=folder/(name+".csv")
        return a.read(p) if p.is_file() and p.stat().st_size else []
    s,=read("fresh_start_summary")
    curve=read("candidate_h30_wealth")
    equity=read("candidate_v112_equity")
    dates=h.calendar(stage,spec)
    a.check([r["date"] for r in curve]==[r["date"] for r in equity]==dates)
    a.check((s["actual_start"],s["actual_end"],float(s["initial_capital"]))==h.window(spec))
    a.check(s["whole_shares"]=="True" and float(s["h30_harvest_rate_pct"])==30)
    m={k:number(s[k]) for k in "initial_capital final_wealth profit total_return_pct cagr_pct max_drawdown_pct sharpe sortino calmar".split()}
    capital=spec["capital"]
    peak=prev=capital
    dd=0
    annual={}
    exposures=[]
    cash=[]
    reserve=[]
    for r,e in zip(curve,equity):
        year=r["date"][:4]
        v=float(r["total_wealth"])
        near(v,float(r["strategy_balance"])+float(r["reserve_balance"]))
        near(float(e["strategy_equity"]),float(r["underlying_v112_equity"]))
        near(float(e["strategy_equity"]),float(e["cash"])+float(e["invested_value"]))
        w=float(r["strategy_balance"])/v
        exposures.append(100*w*float(e["invested_value"])/float(e["strategy_equity"]))
        cash.append(100*w*float(e["cash"])/float(e["strategy_equity"]))
        reserve.append(100*(1-w))
        y=annual.setdefault(year,dict(start=prev,peak=prev,drawdown_pct=0))
        y["peak"]=max(y["peak"],v)
        y["drawdown_pct"]=min(y["drawdown_pct"],100*(v/y["peak"]-1))
        y.update(end=v,return_pct=100*(v/y["start"]-1))
        peak=max(peak,v)
        dd=min(dd,100*(v/peak-1))
        prev=v
    near(prev,m["final_wealth"])
    near(prev-capital,m["profit"])
    near(dd,m["max_drawdown_pct"])
    near(100*(prev/capital-1),m["total_return_pct"])
    market={r["date"]:r for r in read("candidate_daily_market_risk")}
    entries={(r["symbol"],r["trade_date"]):r for r in read("candidate_v112_entries") if r["symbol"]}
    groups=defaultdict(lambda:defaultdict(list))
    trades=[]
    winners=[]
    counts=Counter()
    for t in sorted(read("candidate_v112_trades"),key=lambda x:x["exit_date"]):
        symbol,entry=t["symbol"],t["entry_date"]
        e=entries.get((symbol,entry),{})
        sig=e.get("signal_date","")
        a.check(not sig or sig<entry)
        state=market.get(sig,{})
        pnl=float(t["pnl"])
        row=dict(symbol=symbol,signal=sig,entry=entry,exit_date=t["exit_date"],rank=t["entry_rank"],
                 reason=t["reason"],pnl=pnl,pnl_pct=100*float(t["pnl_pct"]),risk_state=state.get("risk_state") or "unknown",
                 market_bull=state.get("market_bull") or "unknown",breadth=state.get("strong_breadth") or "unknown",
                 entry_price=float(t["entry_price"]),exit_price=float(t["exit_price"]),shares=float(t["shares"]))
        trades.append(row)
        for k in ("reason","symbol","risk_state","market_bull","breadth","rank","exit_date"):
            groups[k][row[k]].append(pnl)
        if row["pnl_pct"]>=50:winners.append([symbol,entry,pnl])
        counts[symbol]+=1
    grouped={k:[dict(key=name,n=len(xs),losses=sum(x<0 for x in xs),pnl=sum(xs)) for name,xs in sorted(g.items(),key=lambda x:sum(x[1]))] for k,g in groups.items()}
    realized=sum(t["pnl"] for t in trades)
    underlying=float(equity[-1]["strategy_equity"])
    open_count=int(float(equity[-1]["positions"]))
    if not open_count:near(realized+capital,underlying)
    skips=folder/"skips.jsonl"
    events=[json.loads(x) for x in skips.read_text(encoding="utf8").splitlines()] if skips.exists() else []
    gross=sum(max(0,t["pnl"]) for t in trades)
    contribution=sum(x[2] for x in winners)
    stats=dict(count=len(trades),wins=sum(t["pnl"]>0 for t in trades),losses=sum(t["pnl"]<0 for t in trades),
               sessions=len(dates),symbols=len(counts),pnl=realized,open_positions=open_count,
               underlying_residual=underlying-capital-realized,h30_overlay=prev-underlying,
               avg_stock_pct=mean(exposures),avg_cash_ex_reserve_pct=mean(cash),avg_reserve_pct=mean(reserve),
               avg_total_cash_pct=100-mean(exposures),super_winners=len(winners),winner_pnl=contribution,
               winner_gross_profit_pct=100*contribution/gross if gross else None,
               skips=dict(Counter(x[2] for x in events)),unknown_market=sum(t["risk_state"]=="unknown" for t in trades))
    note=dict(conclusion=f'{dates[0]} 至 {dates[-1]}，H30 收益 {m["total_return_pct"]:.2f}%，最大回撤 {dd:.2f}%，V112 超级赢家 {len(winners)} 笔。',
              failure_reason="市场分组取信号日，缺失列为 unknown。损益分布不能证明因果。",cause_status="hypothesis",
              next_step="同窗口比较仓位、回撤和大赢家保留率，并用未参与设计的数据复核。")
    return dict(metrics=m,stats=stats,groups=grouped,trades=trades,memory=note,annual=annual,
                monthly=read("h30_monthly_performance"),winners=winners,skips=events)

def retention(base,current):
    keys={(x[0],x[1]) for x in base.get("winners",[])}
    other={(x[0],x[1]) for x in current.get("winners",[])}
    return 100*len(keys&other)/len(keys) if keys else None


def markdown(eid,r):
    def fmt(v):
        return "NA" if v is None else f"{v:.6f}"
    lines=[f"# {eid} · H30",*r["memory"].values(),
           f'对照 {r["baseline_id"]} r{r["baseline_revision"]}。百分比差值按百分点。超级赢家为 V112 单笔净回报至少 50%，保留率按股票和入场日配对。',
           "V112 已平仓损益不含期末未平仓和 H30 资金调整。市场状态按信号日分组。跳过记录仅覆盖整股入场分支。",
           "", "指标 | 对照 | 本次 | 差值", "---|---:|---:|---:"]
    lines.extend(f'{k} | {fmt(r["baseline"][k])} | {fmt(v)} | {fmt(r["delta"][k])}' for k,v in r["metrics"].items())
    for key in ("stats","annual","monthly","groups","trades","skips"):
        lines.extend(["",f"## {key}","","~~~json",json.dumps(r[key],ensure_ascii=False,indent=2),"~~~"])
    return "\n".join(lines)
