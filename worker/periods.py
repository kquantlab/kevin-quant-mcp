"""Read-only H30 reconciliation. All *_pct are percentage points."""
import math
from collections import defaultdict
from datetime import date
from statistics import fmean, stdev

class Fault(ValueError):
    def __init__(self, code):
        self.code=code
        super().__init__(code)

def check(ok,code="INVALID_EQUITY_CURVE"):
    if not ok:raise Fault(code)

def number(x):
    try:
        v=float(x)
    except (ValueError,TypeError,OverflowError):
        raise Fault("INVALID_EQUITY_CURVE") from None
    check(math.isfinite(v))
    return v

def iso(x):
    try:check(date.fromisoformat(x).isoformat()==x)
    except (ValueError,TypeError):raise Fault("INVALID_EQUITY_CURVE") from None
    return x

def near(x,y,tol=.01):
    check(abs(number(x)-number(y))<=tol,"REPORT_INCONSISTENT")

def ratio(returns,down=False):
    subset=[x for x in returns if x<0] if down else returns
    if len(subset)<2:return None
    sd=stdev(subset)
    return math.sqrt(252)*fmean(returns)/sd if sd>1e-14 else None

def series(wealth,equity,summary,calendar):
    check(wealth and equity,"INSUFFICIENT_DATA")
    start,end=iso(summary["actual_start"]),iso(summary["actual_end"])
    days=[iso(x["date"]) for x in wealth]
    check(days==sorted(set(days))==[x["date"] for x in equity])
    check(days==[d for d in calendar if start<=d<=end] and days[0]==start and days[-1]==end)
    capital=number(summary["initial_capital"])
    check(capital>0)
    for key,val in summary.items():
        if key.lower() in {"external_flow","net_flow","cash_flow","external_cash_flow","deposit","withdrawal","deposits","withdrawals","net_cash_flow"}:
            check(not number(val),"UNSUPPORTED_CASH_FLOW")
    peak=prev=capital
    dd=0
    daily=[]
    for w,e in zip(wealth,equity):
        for record in (w,e):
            for key,val in record.items():
                if key.lower() in {"external_flow","net_flow","cash_flow","external_cash_flow","deposit","withdrawal","deposits","withdrawals","net_cash_flow"}:
                    check(not number(val),"UNSUPPORTED_CASH_FLOW")
        total,strategy,reserve,underlying,draw=map(number,(w[k] for k in (
            "total_wealth","strategy_balance","reserve_balance","underlying_v112_equity","total_drawdown")))
        nav,stock,cash=map(number,(e[k] for k in ("strategy_equity","invested_value","cash")))
        check(total>0 and nav>0 and min(strategy,reserve,stock)>=0)
        for name in ("positions","drawdown"):
            if name in e:number(e[name])
        near(total,strategy+reserve)
        near(underlying,nav)
        near(stock+cash,nav)
        peak=max(peak,total)
        near(draw,total/peak-1,1e-8)
        dd=min(dd,draw)
        share=strategy/total/nav
        daily.append(dict(date=w["date"],start=prev,end=total,r=total/prev-1,
                          stock=100*stock*share,cash=100*cash*share,reserve=100*reserve/total,
                          draw=draw*100,strategy_balance=strategy,reserve_balance=reserve))
        prev=total
    near(prev,summary["final_wealth"])
    near(prev-capital,summary["profit"])
    near(100*(prev/capital-1),summary["total_return_pct"],1e-8)
    near(100*dd,summary["max_drawdown_pct"],1e-8)
    return daily

def period_rows(daily,trades,calendar,size):
    grouped=defaultdict(list)
    sessions=defaultdict(list)
    exits=defaultdict(list)
    for d in calendar:sessions[d[:size]].append(d)
    for d in daily:grouped[d["date"][:size]].append(d)
    valid={d["date"] for d in daily}
    for t in trades:
        day=iso(t["exit_date"])
        check(day in valid,"REPORT_INCONSISTENT")
        exits[day[:size]].append((number(t["pnl"]),number(t["pnl_pct"])))
    rows=[]
    for period,items in grouped.items():
        start=peak=items[0]["start"]
        end=items[-1]["end"]
        dd=0
        for d in items:
            peak=max(peak,d["end"])
            dd=min(dd,d["end"]/peak-1)
        # The engine uses pct_change().dropna(): no previous close on inception.
        rs=[d["r"] for d in items if d["date"]!=daily[0]["date"]]
        tx=exits[period]
        # The frozen calendar ends before the last November session.
        partial=len(items)!=len(sessions[period]) or period==calendar[-1][:size]
        rows.append(dict(period=period,start_date=items[0]["date"],end_date=items[-1]["date"],
                         sessions=len(items),start_wealth=start,end_wealth=end,profit=end-start,
                         return_pct=100*(end/start-1),max_drawdown_pct=100*dd,
                         sharpe=ratio(rs),sortino=ratio(rs,True),closed_trades=len(tx),
                         wins=sum(p>0 for p,_ in tx),losses=sum(p<0 for p,_ in tx),
                         avg_stock_pct=fmean(d["stock"] for d in items),
                         avg_cash_pct=fmean(d["cash"] for d in items),
                         avg_reserve_pct=fmean(d["reserve"] for d in items),
                         super_winners=sum(r>=.50 for _,r in tx),partial_period=partial))
    return rows

def compound(rows):
    return (math.prod(1+x["return_pct"]/100 for x in rows)-1)*100

def reconcile(daily,trades,calendar,summary,monthly,count):
    months=period_rows(daily,trades,calendar,7)
    years=period_rows(daily,trades,calendar,4)
    check(len(monthly)==len(months),"REPORT_INCONSISTENT")
    differences=[]
    for r,raw in zip(months,monthly):
        check((raw["month"],raw["start_date"],raw["end_date"])==
              (r["period"],r["start_date"],r["end_date"]),"REPORT_INCONSISTENT")
        block=[d for d in daily if d["date"][:7]==r["period"]]
        first,last=block[0]["end"],block[-1]["end"]
        near(raw["start_wealth"],first)
        near(raw["end_wealth"],last)
        near(raw["profit"],last-first)
        near(raw["return_pct"],100*(last/first-1),1e-8)
        near(raw["intra_month_maxdd_pct"],min(d["draw"] for d in block),1e-8)
        for k in ("strategy_balance","reserve_balance"):near(raw["end_"+k],block[-1][k])
        if abs(first-r["start_wealth"])>.01 or abs(number(raw["intra_month_maxdd_pct"])-r["max_drawdown_pct"])>1e-8:
            differences.append(r["period"])
    for rows in (months,years):
        near(math.fsum(r["profit"] for r in rows),summary["profit"])
        near(compound(rows),summary["total_return_pct"],1e-8)
        near(rows[-1]["end_wealth"],summary["final_wealth"])
        check(sum(r["closed_trades"] for r in rows)==count,"REPORT_INCONSISTENT")
    for r in years:
        near(compound([m for m in months if m["period"][:4]==r["period"]]),r["return_pct"],1e-8)
    return {"annual":years,"monthly":months,"legacy_differences":differences}
