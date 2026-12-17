#!/usr/bin/env python3
"""Fee-aware replay of the v21 "Bear Trap Reversal" short rule.

Ported from /home/local-ai/v21/STRATEGY_RESULTS/SHORT_ONLY_TRADING_BLUEPRINT.md
and FINAL_SHORT_ONLY_STRATEGY.md. The original v21 optimizer was fee-blind; this
harness applies explicit per-side fees so a rule is only trusted if it survives
realistic maker/taker costs.

Usage:
  python3 sim/port_v21_beartrap.py SOL_USDT_1m_1year.csv

Reported full-year (2025-11-25..2026-11-24, SOL -48%, 1.5% risk, 5x cap):
  fee 0.00%  -> +138.6%, PF 1.351, DD 12.5%, 385 trades
  fee 0.02%  ->  +51.6%, PF 1.150, DD 19.3%
  fee 0.05%  ->  -23.3%, PF 0.918, DD 34.3%
"""
import sys, numpy as np, pandas as pd

def ema(x, n):
    return pd.Series(x).ewm(span=n, adjust=False).mean().to_numpy()

def atr(h,l,c,n=14):
    prev=np.r_[c[0],c[:-1]]
    tr=np.maximum(h-l,np.maximum(abs(h-prev),abs(l-prev)))
    return pd.Series(tr).ewm(alpha=1/n,adjust=False).mean().to_numpy()

def rsi(c,n=14):
    d=np.diff(c,prepend=c[0]); up=np.where(d>0,d,0); dn=np.where(d<0,-d,0)
    au=pd.Series(up).ewm(alpha=1/n,adjust=False).mean().to_numpy()
    ad=pd.Series(dn).ewm(alpha=1/n,adjust=False).mean().to_numpy()
    return np.nan_to_num(100-100/(1+au/np.where(ad==0,np.nan,ad)),nan=50)

def adx(h,l,c,n=14):
    up=h-np.r_[h[0],h[:-1]]; dn=np.r_[l[0],l[:-1]]-l
    pdm=np.where((up>dn)&(up>0),up,0.0); ndm=np.where((dn>up)&(dn>0),dn,0.0)
    tr=np.maximum(h-l,np.maximum(abs(h-np.r_[c[0],c[:-1]]),abs(l-np.r_[c[0],c[:-1]])))
    trs=pd.Series(tr).rolling(n).sum()
    pdi=100*pd.Series(pdm).rolling(n).sum()/(trs+1e-9)
    ndi=100*pd.Series(ndm).rolling(n).sum()/(trs+1e-9)
    dx=100*(pdi-ndi).abs()/(pdi+ndi+1e-9)
    return np.nan_to_num(dx.rolling(n).mean().to_numpy(),nan=0.0)

def backtest(csv, fee=0.0005, risk=0.015, lev=5.0, tp1_r=1.8, tp2_r=4.0,
             be_r=1.0, trail_r=2.5, stagnation=180, cooldown=90,
             vol_f=0.85, wick_r=1.2, eng_r=0.65, prox=0.995, window=None):
    df=pd.read_csv(csv,parse_dates=['datetime'])
    df=df.set_index('datetime')
    if window: df=df.loc[window[0]:window[1]]
    c=df['close'].to_numpy(float); h=df['high'].to_numpy(float); l=df['low'].to_numpy(float)
    o=df['open'].to_numpy(float); v=df['volume'].to_numpy(float)
    idx=df.index
    # HTF closed buckets
    def buckets(tf):
        return idx.floor(tf)
    d1=df.resample('1D').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
    h4=df.resample('4h').agg({'close':'last','high':'max','low':'min'}).dropna()
    h1=df.resample('1h').agg({'close':'last','high':'max','low':'min'}).dropna()
    e20d=ema(d1['close'].to_numpy(float),20); s20d=np.r_[0,np.diff(e20d)]
    e20h4=ema(h4['close'].to_numpy(float),20); e50h4=ema(h4['close'].to_numpy(float),50); s20h4=np.r_[0,np.diff(e20h4)]
    c1=h1['close'].to_numpy(float); e20h=ema(c1,20); e50h=ema(c1,50)
    a1=atr(h1['high'].to_numpy(float),h1['low'].to_numpy(float),c1)
    adx1=adx(h1['high'].to_numpy(float),h1['low'].to_numpy(float),c1); rsi1=rsi(c1)
    dkeys=d1.index; h4keys=h4.index; h1keys=h1.index
    vma=pd.Series(v).rolling(20).mean().to_numpy()
    eq=10000.0; start=eq; peak=eq; maxdd=0.0; trades=[]; pos=None; last_exit=None
    n=len(c)
    for t in range(1500,n):
        dt=idx[t]
        if pos is not None:
            mins=(dt-pos['dt'])/np.timedelta64(1,'m')
            if not pos['tp1'] and mins>=stagnation:
                ex=c[t]; sz=pos['cur']; pnl=(pos['entry']-ex)*sz-ex*sz*fee
                pos['pnl']+=pnl; eq+=pos['pnl']; trades.append(pos); last_exit=dt; pos=None; continue
            # BE
            if not pos['be'] and l[t]<=pos['entry']-be_r*pos['d']:
                pos['be']=True; pos['sl']=pos['entry']
            if pos['tp1'] and not pos['trail'] and l[t]<=pos['entry']-trail_r*pos['d']:
                pos['trail']=True; pos['sl']=pos['entry']-1.0*pos['d']
            if h[t]>=pos['sl']:
                ex=max(pos['sl'],o[t]); sz=pos['cur']; pnl=(pos['entry']-ex)*sz-ex*sz*fee
                pos['pnl']+=pnl; eq+=pos['pnl']; trades.append(pos); last_exit=dt; pos=None; continue
            if not pos['tp1'] and l[t]<=pos['tp1p']:
                sz=pos['init']*0.5; pnl=(pos['entry']-pos['tp1p'])*sz-pos['tp1p']*sz*fee
                pos['pnl']+=pnl; pos['cur']-=sz; pos['tp1']=True; pos['be']=True; pos['sl']=pos['entry']
            elif pos['tp1'] and l[t]<=pos['tp2p']:
                ex=pos['tp2p']; sz=pos['cur']; pnl=(pos['entry']-ex)*sz-ex*sz*fee
                pos['pnl']+=pnl; eq+=pos['pnl']; trades.append(pos); last_exit=dt; pos=None; continue
        if pos is not None: continue
        if last_exit is not None and (dt-last_exit)/np.timedelta64(1,'m')<cooldown: continue
        di=np.searchsorted(dkeys,dt.floor('1D'),'left')-1
        if di<20: continue
        i4=np.searchsorted(h4keys,dt.floor('4h'),'left')-1
        i1=np.searchsorted(h1keys,dt.floor('1h'),'left')-1
        if i4<55 or i1<55: continue
        # regime
        if not (d1['close'].iloc[di]<e20d[di] and s20d[di]<=0.05): continue
        if not (e20h4[i4]<e50h4[i4] and s20h4[i4]<=0.02): continue
        if not (c1[i1]<e20h[i1]<e50h[i1]): continue
        if adx1[i1]<22 or rsi1[i1]<36: continue
        # liquidity trap
        hi60=h[max(0,t-60):t].max()
        if h[t]<hi60*prox: continue
        if v[t]<vol_f*vma[t]: continue
        body=abs(c[t]-o[t]); rng=h[t]-l[t]
        if rng<=0.05: continue
        wick=h[t]-max(o[t],c[t])
        rej=(wick>=body*wick_r) and (c[t]<o[t])
        eng=(c[t]<o[t]) and (body/rng>eng_r) and (c[t]<c[t-1])
        if not (rej or eng): continue
        atr1=a1[i1] if not np.isnan(a1[i1]) else 0.5
        sl=round(hi60+0.25*atr1,2); d=sl-c[t]
        if d<0.20 or d>2.00: continue
        notional=min((eq*risk)/d, eq*lev/c[t])
        pos={'dt':dt,'entry':c[t],'sl':sl,'d':d,'tp1p':round(c[t]-tp1_r*d,2),
             'tp2p':round(c[t]-tp2_r*d,2),'init':notional,'cur':notional,'tp1':False,
             'be':False,'trail':False,'pnl':-c[t]*notional*fee}
        peak=max(peak,eq); maxdd=max(maxdd,(peak-eq)/peak)
    tdf=pd.DataFrame(trades)
    if len(tdf)==0: return {'ret':0,'trades':0,'pf':0,'dd':0,'wr':0}
    w=tdf[tdf.pnl>0]['pnl'].sum(); L=abs(tdf[tdf.pnl<0]['pnl'].sum())
    return {'ret':round((eq/start-1)*100,2),'trades':len(tdf),
            'pf':round(w/L,3) if L else 999,'dd':round(maxdd*100,2),
            'wr':round((tdf.pnl>0).mean()*100,1)}

if __name__=='__main__':
    csv=sys.argv[1] if len(sys.argv)>1 else 'SOL_USDT_1m_1year.csv'
    for fee in (0.0,0.0002,0.0005):
        print('full-year fee',fee,backtest(csv,fee=fee))
    for fee in (0.0,0.0002,0.0005):
        print('may-nov fee',fee,backtest(csv,fee=fee,window=('2026-05-25','2026-11-25')))
