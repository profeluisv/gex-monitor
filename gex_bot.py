# GEX MONITOR v4.0 - GitHub Actions + Telegram (HTML)
import re, sys, time
from datetime import date, datetime, timedelta
from statistics import NormalDist
import numpy as np, pandas as pd, requests
from curl_cffi import requests as cf
TICKERS = ["SPX", "SPY"]
TDTE = 1
TOKEN = "8624586813:AAE3Vvh-ic3WIddMJI-b4X2QF6Ii8AP2VD4"
CHAT_ID = "@gex_monitor"
SOLO_SESION = True
TZ = "America/New_York"
MULT, PCT, RMAX, IV_MAX, ZC, TMIN = 100, 0.01, 45, 3.0, 2.0, 1.0 / (252.0 * 6.5)
SL_PCT = 0.01
SYM = {"SPX": "_SPX", "NDX": "_NDX"}
ROOTS = {"SPX": {"SPX", "SPXW"}, "NDX": {"NDX", "NDXP"}}
OCC = re.compile(r"^(?P<root>[A-Z]{1,6}\d?)(?P<date>\d{6})(?P<cp>[CP])(?P<strike>\d{8})$")
H = {"Accept": "application/json, text/plain, */*", "Accept-Language": "en-US,en;q=0.9", "Origin": "https://www.cboe.com", "Referer": "https://www.cboe.com/"}
SES = cf.Session(impersonate="chrome")
INV = NormalDist().inv_cdf
FER = {}
def log(m): print(f"[{pd.Timestamp.now(tz=TZ):%Y-%m-%d %H:%M:%S} NY] {m}", flush=True)
def nth(y, m, wd, n):
 if n > 0:
  d = date(y, m, 1)
  return d + timedelta(days=(wd - d.weekday()) % 7 + 7 * (n - 1))
 last = date(y, m + 1, 1) - timedelta(days=1) if m < 12 else date(y, 12, 31)
 return last - timedelta(days=(last.weekday() - wd) % 7)
def obs(d): return d - timedelta(days=1) if d.weekday() == 5 else (d + timedelta(days=1) if d.weekday() == 6 else d)
def vsanto(y):
 a = y % 19
 b, c = divmod(y, 100)
 d, e = divmod(b, 4)
 f = (b + 8) // 25
 g = (b - f + 1) // 3
 h = (19 * a + b - d - g + 15) % 30
 i, k = divmod(c, 4)
 l = (32 + 2 * e + 2 * i - h - k) % 7
 m = (a + 11 * h + 22 * l) // 451
 x = h + l - 7 * m + 114
 return date(y, x // 31, (x % 31) + 1) - timedelta(days=2)
def feriados(y):
 if y not in FER:
  nyd = date(y, 1, 1)
  fer = {nth(y, 1, 0, 3), nth(y, 2, 0, 3), vsanto(y), nth(y, 5, 0, -1), obs(date(y, 7, 4)), nth(y, 9, 0, 1), nth(y, 11, 3, 4), obs(date(y, 12, 25))}
  if nyd.weekday() == 6: fer.add(date(y, 1, 2))
  elif nyd.weekday() != 5: fer.add(nyd)
  if y >= 2022: fer.add(obs(date(y, 6, 19)))
  FER[y] = fer
 return FER[y]
def es_dia(d): return d.weekday() < 5 and d not in feriados(d.year)
def dias_hab(i, f): return sum(es_dia(i + timedelta(days=k)) for k in range((f - i).days + 1))
def horario(ahora):
 ahora = pd.Timestamp(ahora)
 if ahora.tzinfo is None: ahora = ahora.tz_localize(TZ)
 d = ahora.tz_convert(TZ).date()
 if not es_dia(d): return ahora, None, None
 ch = 13 if d in {nth(d.year, 11, 3, 4) + timedelta(days=1), date(d.year, 7, 3), date(d.year, 12, 24)} else 16
 return ahora, pd.Timestamp(datetime(d.year, d.month, d.day, 9, 30), tz=TZ), pd.Timestamp(datetime(d.year, d.month, d.day, ch, 0), tz=TZ)
def estado_sesion(ahora):
 ahora, abre, cierra = horario(ahora)
 if abre is None or ahora >= cierra: return "cierre"
 return "pre" if ahora < abre else "sesion"
phi = lambda x: np.exp(-0.5 * x * x) / np.sqrt(2.0 * np.pi)
txt = lambda m: f"{m:.0f} min" if m < 120 else (f"{m / 60:.1f} h" if m < 2880 else f"{m / 1440:.1f} days")
def fm(x):
 a = abs(x)
 if a >= 1e6: return f"{x / 1e6:+.1f}M"
 if a >= 1e3: return f"{x / 1e3:+.0f}K"
 return f"{x:+.0f}"
def gs(x):
 a = abs(x)
 s = "+" if x >= 0 else "-"
 if a >= 1e6: return f"{s}${a / 1e6:.1f}M"
 if a >= 1e3: return f"{s}${a / 1e3:.0f}K"
 return f"{x:+.0f}"
def px(v): return f"{v:.2f}" if v < 100 else f"{v:.0f}"
def num(x):
 try:
  v = float(x)
  return v if np.isfinite(v) else None
 except (TypeError, ValueError): return None
def descargar(tk):
 url = f"https://cdn.cboe.com/api/global/delayed_quotes/options/{SYM.get(tk, tk)}.json"
 err = None
 for i in range(3):
  try:
   r = SES.get(url, headers=H, timeout=30)
   if r.status_code == 403: raise ValueError(f"403 Forbidden ({r.url})")
   r.raise_for_status()
   p = r.json()
   _ = p["data"]["current_price"], p["data"]["options"]
   return p
  except Exception as e:
   err = e
   time.sleep(2 * (i + 1))
 log(f"Error con {tk}: {err}")
def hora_dato(p):
 tr = [t for t in (o.get("last_trade_time") for o in p["data"]["options"]) if isinstance(t, str) and t.strip()]
 for v, z in ([(max(tr), TZ)] if tr else []) + [(p.get("timestamp"), "UTC"), (p["data"].get("last_trade_time"), "UTC")]:
  try: t = pd.Timestamp(v)
  except (ValueError, TypeError): continue
  if not pd.isna(t): return (t.tz_localize(z) if t.tzinfo is None else t).tz_convert(TZ)
def sub_impl(spot, K, GRP, SG, BID, ASK):
 q = {}
 for k, g, sg, b, a in zip(K, GRP, SG, BID, ASK):
  if np.isfinite(b) and np.isfinite(a) and b > 0 and a >= b: q[(k, g, sg > 0)] = ((a + b) / 2.0, a - b)
 est = []
 for (k, g, c), (mc, sc) in q.items():
  if c and (k, g, False) in q:
   mp, sp = q[(k, g, False)]
   est.append((abs(k - spot), sc + sp, k + mc - mp))
 if len(est) < 3: return None
 return float(np.median([x[2] for x in sorted(sorted(est, key=lambda x: x[0])[:20], key=lambda x: x[1])[:5]]))
def calibrar_t(s, iv, g, d, ec):
 ok = np.isfinite(g) & np.isfinite(d) & (g > 0) & np.where(ec, (d > 0) & (d < 1), (d < 0) & (d > -1))
 if ok.sum() < 3: return None
 iv, g, d, ec = iv[ok], g[ok], d[ok], ec[ok]
 top = g >= 0.5 * g.max()
 d1 = np.array([INV(x if c else x + 1.0) for x, c in zip(d[top], ec[top])])
 t = (phi(d1) / (s * iv[top] * g[top])) ** 2
 t = t[np.isfinite(t) & (t > 0)]
 return float(np.median(t)) if len(t) else None
def iv_otm(K, GRP, SG, IV, s_ref):
 ps = {}
 for k, g, sg, iv in zip(K, GRP, SG, IV): ps.setdefault((k, g), {})[sg > 0] = iv
 out = np.empty(len(K))
 for n, (k, g, sg) in enumerate(zip(K, GRP, SG)):
  l = ps[(k, g)]
  out[n] = (l[True] if k >= s_ref else l[False]) if (True in l and False in l) else l[sg > 0]
 return out
def iv_spot(K, DTE, IVU, s_ref):
 mk = DTE == DTE.max()
 ks, ivs = K[mk], IVU[mk]
 if len(ks) == 0: return None
 uk, inv = np.unique(ks, return_inverse=True)
 u = np.array([ivs[inv == i].mean() for i in range(len(uk))])
 if len(uk) == 1 or s_ref <= uk[0]: return float(u[0])
 if s_ref >= uk[-1]: return float(u[-1])
 hi = int(np.searchsorted(uk, s_ref))
 lo = hi - 1
 k0, k1 = uk[lo], uk[hi]
 if k1 <= k0: return float(u[lo])
 w = (s_ref - k0) / (k1 - k0)
 var = (1.0 - w) * (u[lo] ** 2) + w * (u[hi] ** 2)
 return float(np.sqrt(var)) if var > 0 else None
def muros(ks, gc, gp):
 if gc.max() > 0 and gp.max() > 0:
  ic, ip = int(np.argmax(gc)), int(np.argmax(gp))
  if ks[ic] > ks[ip]: return float(ks[ic]), float(ks[ip])
  mejor = None
  mp = ks < ks[ic]
  if mp.any() and gp[mp].max() > 0:
   j = int(np.flatnonzero(mp)[np.argmax(gp[mp])])
   mejor = (gc[ic] + gp[j], float(ks[ic]), float(ks[j]))
  mc = ks > ks[ip]
  if mc.any() and gc[mc].max() > 0:
   j = int(np.flatnonzero(mc)[np.argmax(gc[mc])])
   cand = (gc[j] + gp[ip], float(ks[j]), float(ks[ip]))
   if mejor is None or cand[0] > mejor[0]: mejor = cand
  return (mejor[1], mejor[2]) if mejor is not None else (None, None)
 return (float(ks[np.argmax(gc)]) if gc.max() > 0 else None), (float(ks[np.argmax(gp)]) if gp.max() > 0 else None)
def lados(ks, gc, gp, cw, pw, gvn):
 nt = lambda k: float(gc[int(np.searchsorted(ks, k))] - gp[int(np.searchsorted(ks, k))])
 vc = max(((k, v) for k, v in gvn.items() if v > 0), key=lambda x: x[1], default=None)
 vp = min(((k, v) for k, v in gvn.items() if v < 0), key=lambda x: x[1], default=None)
 def lista(oi_k, vo, arr):
  d = {}
  for k, n, t in ([(oi_k, nt(oi_k), "OI")] if oi_k is not None else []) + ([(vo[0], vo[1], "Vol")] if vo else []):
   if k not in d or abs(n) > abs(d[k][0]):
    d[k] = (n, t)
  top = sorted(((k, n, t) for k, (n, t) in d.items()), key=lambda x: -abs(x[1]))
  rest = [(float(ks[i]), nt(ks[i]), "OI") for i in np.argsort(-arr) if arr[i] > 0 and float(ks[i]) not in d]
  return top + rest
 cl, pl = lista(cw, vc, gc), lista(pw, vp, gp)
 c, p = (cl[0] if cl else None), (pl[0] if pl else None)
 if c and p and c[0] == p[0]:
  if abs(c[1]) >= abs(p[1]):
   p = next((x for x in pl if x[0] != c[0]), None)
  else:
   c = next((x for x in cl if x[0] != p[0]), None)
 return c, p
def rango(tk, hoy):
 try:
  r = SES.get(f"https://cdn.cboe.com/api/global/delayed_quotes/charts/intraday/{SYM.get(tk, tk)}.json", headers=H, timeout=30)
  r.raise_for_status()
  hs, ls, fin = [], [], False
  for b in r.json()["data"]:
   t = pd.Timestamp(b["datetime"])
   if t.tzinfo is not None:
    t = t.tz_convert("America/New_York")
   if t.date() != hoy:
    continue
   q = b.get("price") or b
   h, l = num(q.get("high")), num(q.get("low"))
   hm = t.hour * 100 + t.minute
   if hm > 1030:
    fin = True
   elif hm >= 930 and h and l and h > 0 and l > 0:
    hs.append(h)
    ls.append(l)
  return (max(hs), min(ls)) if fin and hs else None
 except Exception as e:
  log(f"Intraday error {tk}: {e}")
def strat(net, spot, rng):
 if rng is None or net >= 0:
  return None
 hi, lo = rng
 if spot > hi: return ("LONG", spot, SL_PCT, 2.0 * SL_PCT, hi)
 if spot < lo: return ("SHORT", spot, SL_PCT, 2.0 * SL_PCT, lo)
 return None
def pcs(v, base, s1):
 if not base: return ""
 parts = [f"{(v / base - 1) * 100:+.2f}%"]
 if s1 and s1 > 0: parts.append(f"{(v - base) / s1:+.1f}σ")
 return " ".join(parts)
def calcular_gex(tk, ahora):
 p = descargar(tk)
 if p is None: return None
 dd = p["data"]
 spot, ops = num(dd["current_price"]), dd["options"]
 if spot is None or spot <= 0 or not ops:
  log(f"Invalid Cboe data for {tk}.")
  return None
 mx, mn = [x if x is not None and x > 0 else None for x in (num(dd.get("high")), num(dd.get("low")))]
 if mx is not None and mn is not None and mn > mx: mx = mn = None
 hoy = ahora.date()
 _, abre, cierra = horario(ahora)
 ts = hora_dato(p)
 P, V, cache = [], [], {}
 for o in ops:
  m = OCC.match(str(o.get("option", "")))
  if not m or m.group("root") not in ROOTS.get(tk, {tk}): continue
  try: exp = datetime.strptime(m.group("date"), "%y%m%d").date()
  except ValueError: continue
  if exp < hoy: continue
  if exp not in cache: cache[exp] = max(0, dias_hab(hoy, exp) - 1)
  iv, oi, vol = num(o.get("iv")), num(o.get("open_interest")), max(0.0, num(o.get("volume")) or 0.0)
  if iv is None or not (0 < iv <= IV_MAX): continue
  stk, ec, gkey = int(m.group("strike")) / 1000.0, m.group("cp") == "C", (exp.toordinal(), m.group("root"))
  if vol > 0: V.append((cache[exp], ec, stk, iv, vol, gkey))
  if oi is None or oi <= 0: continue
  P.append((exp, m.group("root"), cache[exp], ec, stk, iv, oi) + tuple(np.nan if x is None else x for x in (num(o.get(k)) for k in ("gamma", "delta", "bid", "ask"))))
 if not P:
  log(f"No valid contracts for {tk}.")
  return None
 dtes = sorted({x[2] for x in P})
 el = [x for x in dtes if x <= TDTE] or [min(dtes, key=lambda x: (abs(x - TDTE), x))]
 sel = [x for x in P if x[2] in el]
 if not any(x[3] for x in sel) or all(x[3] for x in sel):
  log(f"Incoherent data (calls/puts) for {tk}.")
  return None
 d0, d1 = min(x[2] for x in sel), max(x[2] for x in sel)
 rd = f"{d0}" if d0 == d1 else f"{d0}-{d1}"
 A = lambda i: np.array([x[i] for x in sel])
 K, IV, OI, DTE, GV, DV, BID, ASK = A(4), A(5), A(6), A(2), A(7), A(8), A(9), A(10)
 SG = np.where(A(3), 1.0, -1.0)
 gid = {g: i for i, g in enumerate(sorted({(x[0].toordinal(), x[1]) for x in sel}))}
 GRP = np.array([gid[(x[0].toordinal(), x[1])] for x in sel])
 s_ref = sub_impl(spot, K, GRP, SG, BID, ASK)
 if s_ref is None or not np.isfinite(s_ref) or abs(s_ref / spot - 1) > 0.05: s_ref = spot
 IVU = iv_otm(K, GRP, SG, IV, s_ref)
 iv_s = iv_spot(K, DTE, IVU, s_ref)
 TM = {}
 for gi in np.unique(GRP):
  mk = GRP == gi
  t = calibrar_t(s_ref, IVU[mk], GV[mk], DV[mk], SG[mk] > 0)
  TM[gi] = t if (t is not None and 1e-6 < t < 0.1) else max(int(DTE[mk][0]), 0.5) / 252.0
 S_ = IVU * np.sqrt(np.array([TM[g] for g in GRP]))
 if not (np.isfinite(S_).all() and (S_ > 0).all()):
  log(f"Corrupted data (IV/T) in {tk}.")
  return None
 def gm(pr):
  q = np.asarray(pr, dtype=float)
  return phi(np.log(q[:, None] / K[None, :]) / S_[None, :] + 0.5 * S_[None, :]) / (q[:, None] * S_[None, :])
 def curva(pr):
  q = np.asarray(pr, dtype=float)
  return (gm(q) * (OI * SG * MULT)[None, :]).sum(axis=1) * q ** 2 * PCT
 gi_ = gm([s_ref])[0] * OI * SG * (MULT * s_ref ** 2 * PCT)
 net = float(gi_.sum())
 ks = np.unique(K)
 ik, ec = np.searchsorted(ks, K), SG > 0
 gc, gn = np.zeros(len(ks)), np.zeros(len(ks))
 np.add.at(gc, ik[ec], gi_[ec])
 np.add.at(gn, ik[~ec], gi_[~ec])
 gp = -gn
 cw, pw = muros(ks, gc, gp)
 iv_map = {(float(k), int(g)): float(u) for k, g, u in zip(K, GRP, IVU)}
 gvn = {}
 for dte_v, ec_v, kv, iv_v, vol_v, gkey_v in V:
  if dte_v not in el: continue
  g_id = gid.get(gkey_v)
  iv_u = iv_map.get((kv, g_id), iv_v) if g_id is not None else iv_v
  t_u = max(TM[g_id], TMIN) if g_id is not None else max(float(dte_v), 0.5) / 252.0
  tv = iv_u * np.sqrt(t_u)
  if not (np.isfinite(tv) and tv > 0): continue
  gv = float(phi(np.log(s_ref / kv) / tv + 0.5 * tv) / (s_ref * tv)) * (MULT * s_ref ** 2 * PCT) * vol_v * (1.0 if ec_v else -1.0)
  if np.isfinite(gv): gvn[kv] = gvn.get(kv, 0.0) + gv
 c, p = lados(ks, gc, gp, cw, pw, gvn)
 flip = None
 if len(ks) > 1:
  v = curva(ks)
  a, b, rs = v[:-1], v[1:], []
  for i in np.where(((a < 0) & (b >= 0)) | ((a > 0) & (b <= 0)))[0]:
   lo, hi, flo = ks[i], ks[i + 1], v[i]
   for _ in range(60):
    mid = 0.5 * (lo + hi)
    f_ = curva([mid])[0]
    if f_ == 0:
     lo = hi = mid
     break
    if f_ * flo > 0: lo, flo = mid, f_
    else: hi = mid
   rs.append(0.5 * (lo + hi))
  if rs: flip = float(min(rs, key=lambda x: abs(x - spot)))
 ret = (ahora - ts).total_seconds() / 60 if ts is not None else None
 fresco = ret is not None and ret <= RMAX and (abre is None or ts >= abre)
 pre = abre is not None and ahora < abre
 ap = num(dd.get("open")) if not pre else None
 if ap is not None and (ap <= 0 or abs(spot / ap - 1) > 0.5): ap = None
 base = ap if ap is not None else spot
 s1 = base * iv_s / np.sqrt(252.0) if (iv_s is not None and iv_s > 0) else None
 rng = rango(tk, hoy) if (fresco and not pre) else None
 st = strat(net, spot, rng)
 return {"t": tk, "dte": rd, "spot": spot, "iv": iv_s, "mx": mx, "mn": mn, "c": c, "p": p,
   "flip": flip, "net": net, "ret": ret, "fresco": fresco, "ts": ts, "ap": ap, "base": base, "s1": s1,
   "st": st, "rng": rng}
def esc(s): return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
def mensaje(res, ahora_ny, sin=None, plan=False):
 sin = sin or []
 if not res and not sin: return None
 fd = [r["ts"] for r in res if r["ts"] is not None]
 if plan:
  L = ["<b>GEX Monitor v4.0 · PRE-OPEN PLAN</b>", f"{ahora_ny:%Y-%m-%d}", f"Close data: {max(fd):%Y-%m-%d}" if fd else "Last close data", ""]
 else:
  L = ["<b>GEX Monitor v4.0</b>", f"{ahora_ny:%Y-%m-%d}", f"{ahora_ny:%H:%M} NY", ""]
 disp = False
 def fila(em, lab, v, base, s1, g=None, warn=False):
  t = f"{lab:<5}{px(v):>5} {pcs(v, base, s1):<12}"
  if g is not None: t += f" {g}"
  return f"{em} <code>{esc(t.rstrip())}</code>" + (" ⚠️" if warn else "")
 for r in res:
  base, s1, c, p = r["base"], r["s1"], r["c"], r["p"]
  em = "🟢" if r["net"] > 0 else ("🔴" if r["net"] < 0 else "⚪")
  b = "--------------------\n" f"<b>{esc(r['t'])}</b> · DTE: {r['dte']}\n"
  if r["ap"] is not None: b += f"Open: ${r['ap']:.2f}\n"
  if r["iv"] is not None: b += f"IV: {r['iv'] * 100:.1f}%\n"
  if r["mx"] is not None and r["mn"] is not None: b += f"1D: ${r['mn']:.2f} / ${r['mx']:.2f} ({(r['mx'] / r['mn'] - 1) * 100:.2f}%)\n"
  if r["rng"]: b += f"9:30-10:30: ${r['rng'][1]:.2f} / ${r['rng'][0]:.2f}\n"
  b += f"\n{em} <b>NET GEX: {gs(r['net'])}</b>\n\n"
  rows = []
  if c is not None:
   w = c[1] < 0
   disp = disp or w
   rows.append((c[0], 3, fila("🟩", f"C {c[2]}", c[0], base, s1, gs(c[1]), w)))
  rows.append((r["spot"], 2, fila("🟧", "S", r["spot"], base, s1)))
  if p is not None:
   w = p[1] > 0
   disp = disp or w
   rows.append((p[0], 0, fila("🟥", f"P {p[2]}", p[0], base, s1, gs(p[1]), w)))
  if r["flip"] is not None:
   rows.append((r["flip"], 1, fila("🟦", "F", r["flip"], base, s1)))
  rows.sort(key=lambda x: (x[0] is not None, x[0] if x[0] is not None else 0.0, x[1]), reverse=True)
  b += "\n".join(x[2] for x in rows) + "\n"
  if r["st"] is not None:
   side, entry, slp, tpp, lvl = r["st"]
   sl = entry * (1 - slp) if side == "LONG" else entry * (1 + slp)
   tp = entry * (1 + tpp) if side == "LONG" else entry * (1 - tpp)
   op = "&gt;" if side == "LONG" else "&lt;"
   b += f"\n🎯 <b>{side}</b> · Spot {op} {lvl:.2f}\nSL {px(sl)} ({slp * 100:.1f}%) · TP {px(tp)} ({tpp * 100:.1f}%) · RR 1:{tpp / slp:.0f}\n"
  if not r["fresco"] and not plan:
   b += f"\n⚠️ Stale data (delay {txt(r['ret']) if r['ret'] is not None else '?'})\n"
  L.append(b)
 if sin: L.append(f"⚠️ No fresh data: {', '.join(sin)}\n")
 if disp: L.append("⚠️ Disputed wall: opposite side dominates that strike.")
 return "\n".join(L).strip()
def partes(m, n=4000):
 bl = m.split("--------------------\n")
 out, cur = [], bl[0]
 for b in bl[1:]:
  b = "--------------------\n" + b
  if len(cur) + len(b) > n and cur.strip(): out.append(cur); cur = b
  else: cur += b
 out.append(cur)
 return [x.strip() for x in out if x.strip()]
def enviar(m):
 url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
 for parte in partes(m):
  for i in range(3):
   try:
    requests.post(url, json={"chat_id": CHAT_ID, "text": parte, "parse_mode": "HTML", "disable_web_page_preview": True}, timeout=20).raise_for_status()
    break
   except requests.RequestException as e:
    log(f"Telegram error ({i + 1}): {e}")
    if i == 2: return False
    time.sleep(2 * (i + 1))
 return True
def main():
 forzar = "--forzar" in sys.argv
 ahora = pd.Timestamp.now(tz=TZ)
 estado = estado_sesion(ahora)
 plan = estado == "pre"
 if SOLO_SESION and estado not in ("sesion", "pre") and not forzar:
  log(f"NY session '{estado}'. Skipping send.")
  return
 res, sin = [], []
 for i, t in enumerate(TICKERS):
  r = calcular_gex(t, ahora)
  if r is None: sin.append(t)
  else: res.append(r)
  if i < len(TICKERS) - 1: time.sleep(1.5)
 if not res:
  log("No valid Cboe data.")
  sys.exit(1)
 if not forzar and not plan:
  fr = [r for r in res if r["fresco"]]
  sin += [r["t"] for r in res if not r["fresco"]]
  if not fr:
   log("Stale Cboe data. Skipping send.")
   return
  res = fr
 if sin: log(f"No fresh data for: {', '.join(sin)}")
 m = mensaje(res, ahora, sin, plan)
 if m and enviar(m): log(f"Report sent to {CHAT_ID} ({len(res)} tickers).")
 else:
  log("Failed to send report to Telegram.")
  sys.exit(1)
if __name__ == "__main__":
 main()
