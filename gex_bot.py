# GEX MONITOR v17.1 - GitHub Actions + Telegram
import re
import sys
import time
from datetime import date, datetime, timedelta
from statistics import NormalDist
import numpy as np
import pandas as pd
import requests
from curl_cffi import requests as cffi_requests
TICKERS = ['SPX', 'SPY', 'QQQ', 'GLD', 'USO', 'IBIT']
TARGET_DTE = 1
TOKEN = '8624586813:AAE3Vvh-ic3WIddMJI-b4X2QF6Ii8AP2VD4'
CHAT_ID = '@gex_monitor'
ENVIAR_SOLO_EN_SESION = True
NYSE_TZ = 'America/New_York'
MULT_CONTRATO = 100
PCT_MOV = 0.01
DATO_MAX_RETRASO_MIN = 45
IV_MAX = 3.0
CBOE_SYMBOL = {'SPX': '_SPX'}
CBOE_ROOTS = {'SPX': {'SPX', 'SPXW'}}
OCC_REGEX = re.compile('^(?P<root>[A-Z]{1,6}\\d?)(?P<date>\\d{6})(?P<cp>[CP])(?P<strike>\\d{8})$')
HEADERS = {'Accept': 'application/json, text/plain, */*', 'Accept-Language': 'en-US,en;q=0.9', 'Origin': 'https://www.cboe.com', 'Referer': 'https://www.cboe.com/'}
_SESSION = cffi_requests.Session(impersonate='chrome')
_INV = NormalDist().inv_cdf
_FERIADOS = {}

def log(msg):
	print(f'[{pd.Timestamp.now(tz=NYSE_TZ):%Y-%m-%d %H:%M:%S} NY] {msg}', flush=True)

def _nth_weekday(year, month, weekday, n):
	if n > 0:
		d = date(year, month, 1)
		return d + timedelta(days=(weekday - d.weekday()) % 7 + 7 * (n - 1))
	last = date(year, month + 1, 1) - timedelta(days=1) if month < 12 else date(year, 12, 31)
	return last - timedelta(days=(last.weekday() - weekday) % 7)

def _observado(d):
	if d.weekday() == 5:
		return d - timedelta(days=1)
	if d.weekday() == 6:
		return d + timedelta(days=1)
	return d

def _viernes_santo(y):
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
	return date(y, x // 31, x % 31 + 1) - timedelta(days=2)

def _feriados_nyse(y):
	if y not in _FERIADOS:
		nyd = date(y, 1, 1)
		fer = {_nth_weekday(y, 1, 0, 3), _nth_weekday(y, 2, 0, 3), _viernes_santo(y), _nth_weekday(y, 5, 0, -1), _observado(date(y, 7, 4)), _nth_weekday(y, 9, 0, 1), _nth_weekday(y, 11, 3, 4), _observado(date(y, 12, 25))}
		if nyd.weekday() == 6:
			fer.add(date(y, 1, 2))
		elif nyd.weekday() != 5:
			fer.add(nyd)
		if y >= 2022:
			fer.add(_observado(date(y, 6, 19)))
		_FERIADOS[y] = fer
	return _FERIADOS[y]

def _es_dia_nyse(d):
	return d.weekday() < 5 and d not in _feriados_nyse(d.year)

def _dia_nyse_anterior(d):
	cur = d - timedelta(days=1)
	while not _es_dia_nyse(cur):
		cur -= timedelta(days=1)
	return cur

def _dias_habiles(inicio, fin):
	cur, n = (inicio, 0)
	while cur <= fin:
		if _es_dia_nyse(cur):
			n += 1
		cur += timedelta(days=1)
	return n

def horario_hoy(ahora):
	ahora = pd.Timestamp(ahora)
	if ahora.tzinfo is None:
		ahora = ahora.tz_localize(NYSE_TZ)
	dia = ahora.tz_convert(NYSE_TZ).date()
	if not _es_dia_nyse(dia):
		return (ahora, None, None)
	medios_dias = {_nth_weekday(dia.year, 11, 3, 4) + timedelta(days=1), date(dia.year, 7, 3), date(dia.year, 12, 24)}
	ch = 13 if dia in medios_dias else 16
	abre = pd.Timestamp(datetime(dia.year, dia.month, dia.day, 9, 30), tz=NYSE_TZ)
	cierra = pd.Timestamp(datetime(dia.year, dia.month, dia.day, ch, 0), tz=NYSE_TZ)
	return (ahora, abre, cierra)

def _dia_nyse_siguiente(d):
	cur = d + timedelta(days=1)
	while not _es_dia_nyse(cur):
		cur += timedelta(days=1)
	return cur

def estado_sesion(ahora):
	ahora, abre, cierra = horario_hoy(ahora)
	if abre is None:
		dia_siguiente = _dia_nyse_siguiente(ahora.date())
		return 'pre' if dia_siguiente == ahora.date() + timedelta(days=1) else 'cierre'
	if ahora >= cierra:
		return 'cierre'
	return 'pre' if ahora < abre else 'sesion'

def _phi(x):
	return np.exp(-0.5 * x * x) / np.sqrt(2.0 * np.pi)

def _fm(x):
	a = abs(x)
	if a >= 1000000.0:
		return f'{x / 1000000.0:+.1f}M'
	if a >= 1000.0:
		return f'{x / 1000.0:+.0f}K'
	return f'{x:+.0f}'

def _txt_retraso(m):
	if m < 120:
		return f'{m:.0f} min'
	if m < 2880:
		return f'{m / 60:.1f} h'
	return f'{m / 1440:.1f} días'

def _num(x):
	try:
		v = float(x)
		return v if np.isfinite(v) else None
	except (TypeError, ValueError):
		return None

def descargar_cadena(ticker, reintentos=3):
	simbolo = CBOE_SYMBOL.get(ticker.upper(), ticker.upper())
	url = f'https://cdn.cboe.com/api/global/delayed_quotes/options/{simbolo}.json'
	err = None
	for i in range(reintentos):
		try:
			r = _SESSION.get(url, headers=HEADERS, timeout=30)
			if r.status_code == 403:
				raise ValueError(f'403 Forbidden ({r.url})')
			r.raise_for_status()
			payload = r.json()
			_ = (payload['data']['current_price'], payload['data']['options'])
			return payload
		except Exception as e:
			err = e
			time.sleep(2 * (i + 1))
	log(f'Error con {ticker}: {err}')
	return None

def hora_dato(payload):
	trades = [t for t in (o.get('last_trade_time') for o in payload['data']['options']) if isinstance(t, str) and t.strip()]
	cand = ([(max(trades), NYSE_TZ)] if trades else []) + [(payload.get('timestamp'), 'UTC'), (payload['data'].get('last_trade_time'), 'UTC')]
	for valor, zona in cand:
		try:
			t = pd.Timestamp(valor)
		except (ValueError, TypeError):
			continue
		if not pd.isna(t):
			return (t.tz_localize(zona) if t.tzinfo is None else t).tz_convert(NYSE_TZ)
	return None

def subyacente_implicito(spot, K, GRP, SG, BID, ASK):
	q = {}
	for k, g, sg, b, a in zip(K, GRP, SG, BID, ASK):
		if np.isfinite(b) and np.isfinite(a) and (b > 0) and (a >= b):
			q[k, g, sg > 0] = ((a + b) / 2.0, a - b)
	est = []
	for (k, g, call), (mc, sc) in q.items():
		if call and (k, g, False) in q:
			mp, sp = q[k, g, False]
			est.append((abs(k - spot), sc + sp, k + mc - mp))
	if len(est) < 3:
		return None
	cerca = sorted(sorted(est, key=lambda x: x[0])[:20], key=lambda x: x[1])[:5]
	return float(np.median([x[2] for x in cerca]))

def calibrar_t(s, iv, g, d, es_call):
	ok = np.isfinite(g) & np.isfinite(d) & (g > 0) & np.where(es_call, (d > 0) & (d < 1), (d < 0) & (d > -1))
	if ok.sum() < 3:
		return None
	iv, g, d, es_call = (iv[ok], g[ok], d[ok], es_call[ok])
	top = g >= 0.5 * g.max()
	d1 = np.array([_INV(x if c else x + 1.0) for x, c in zip(d[top], es_call[top])])
	t = (_phi(d1) / (s * iv[top] * g[top])) ** 2
	t = t[np.isfinite(t) & (t > 0)]
	return float(np.median(t)) if len(t) else None

def iv_otm(K, GRP, SG, IV, s_ref):
	por_strike = {}
	for k, g, sg, iv in zip(K, GRP, SG, IV):
		por_strike.setdefault((k, g), {})[sg > 0] = iv
	out = np.empty(len(K))
	for n, (k, g, sg) in enumerate(zip(K, GRP, SG)):
		lados = por_strike[k, g]
		if True in lados and False in lados:
			out[n] = lados[True] if k >= s_ref else lados[False]
		else:
			out[n] = lados[sg > 0]
	return out

def iv_spot(K, DTE, IVU, s_ref):
	mk = DTE == DTE.max()
	ks, ivs = (K[mk], IVU[mk])
	if len(ks) == 0:
		return None
	uk, inv = np.unique(ks, return_inverse=True)
	uiv = np.array([ivs[inv == i].mean() for i in range(len(uk))])
	if len(uk) == 1 or s_ref <= uk[0]:
		return float(uiv[0])
	if s_ref >= uk[-1]:
		return float(uiv[-1])
	hi = int(np.searchsorted(uk, s_ref))
	lo = hi - 1
	k0, k1 = (uk[lo], uk[hi])
	if k1 <= k0:
		return float(uiv[lo])
	w = (s_ref - k0) / (k1 - k0)
	var = (1.0 - w) * uiv[lo] ** 2 + w * uiv[hi] ** 2
	return float(np.sqrt(var)) if var > 0 else None

def _resolver_muros(ks, gc, gp):
	if gc.max() > 0 and gp.max() > 0:
		ic, ip = (int(np.argmax(gc)), int(np.argmax(gp)))
		if ks[ic] > ks[ip]:
			return (float(ks[ic]), float(ks[ip]))
		mejor = None
		m_p = ks < ks[ic]
		if m_p.any() and gp[m_p].max() > 0:
			j = int(np.flatnonzero(m_p)[np.argmax(gp[m_p])])
			mejor = (gc[ic] + gp[j], float(ks[ic]), float(ks[j]))
		m_c = ks > ks[ip]
		if m_c.any() and gc[m_c].max() > 0:
			j = int(np.flatnonzero(m_c)[np.argmax(gc[m_c])])
			cand = (gc[j] + gp[ip], float(ks[j]), float(ks[ip]))
			if mejor is None or cand[0] > mejor[0]:
				mejor = cand
		return (mejor[1], mejor[2]) if mejor is not None else (None, None)
	cw = float(ks[np.argmax(gc)]) if gc.max() > 0 else None
	pw = float(ks[np.argmax(gp)]) if gp.max() > 0 else None
	return (cw, pw)

def calcular_gex(ticker, target_dte=TARGET_DTE, payload=None, ahora=None):
	ticker = ticker.upper()
	payload = descargar_cadena(ticker) if payload is None else payload
	if payload is None:
		return None
	spot = _num(payload['data']['current_price'])
	options = payload['data']['options']
	if spot is None or spot <= 0 or (not options):
		log(f'Datos de Cboe inválidos para {ticker}.')
		return None
	maximo, minimo = (_num(payload['data'].get('high')), _num(payload['data'].get('low')))
	if maximo is not None and maximo <= 0:
		maximo = None
	if minimo is not None and minimo <= 0:
		minimo = None
	if maximo is not None and minimo is not None and (minimo > maximo):
		maximo = minimo = None
	ahora = ahora if ahora is not None else pd.Timestamp.now(tz=NYSE_TZ)
	hoy = pd.Timestamp(ahora).tz_convert(NYSE_TZ).date()
	_, abre, _ = horario_hoy(ahora)
	ts_dato = hora_dato(payload)
	raices = CBOE_ROOTS.get(ticker, {ticker})
	exp_cache, parsed = ({}, [])
	for opt in options:
		m = OCC_REGEX.match(str(opt.get('option', '')))
		if not m or m.group('root') not in raices:
			continue
		try:
			exp = datetime.strptime(m.group('date'), '%y%m%d').date()
		except ValueError:
			continue
		if exp < hoy:
			continue
		if exp not in exp_cache:
			exp_cache[exp] = max(0, _dias_habiles(hoy, exp) - 1)
		iv, oi = (_num(opt.get('iv')), _num(opt.get('open_interest')))
		if iv is None or oi is None or (not 0 < iv <= IV_MAX) or (oi <= 0):
			continue
		g, d = (_num(opt.get('gamma')), _num(opt.get('delta')))
		b, a = (_num(opt.get('bid')), _num(opt.get('ask')))
		parsed.append({'exp': exp, 'root': m.group('root'), 'dte': exp_cache[exp], 'call': m.group('cp') == 'C', 'strike': int(m.group('strike')) / 1000.0, 'iv': iv, 'oi': oi, 'g': np.nan if g is None else g, 'd': np.nan if d is None else d, 'bid': np.nan if b is None else b, 'ask': np.nan if a is None else a})
	if not parsed:
		log(f'No hay contratos válidos para {ticker}.')
		return None
	dtes = sorted({p['dte'] for p in parsed})
	elegidos = [x for x in dtes if x <= target_dte] or [min(dtes, key=lambda x: (abs(x - target_dte), x))]
	sel = [p for p in parsed if p['dte'] in elegidos]
	if not any((p['call'] for p in sel)) or all((p['call'] for p in sel)):
		log(f'Datos incoherentes (calls/puts) para {ticker}.')
		return None
	d0, d1 = (min((p['dte'] for p in sel)), max((p['dte'] for p in sel)))
	rango_dte = f'{d0}' if d0 == d1 else f'{d0}-{d1}'
	K = np.array([p['strike'] for p in sel])
	IV = np.array([p['iv'] for p in sel])
	OI = np.array([p['oi'] for p in sel])
	SG = np.array([1.0 if p['call'] else -1.0 for p in sel])
	DTE = np.array([p['dte'] for p in sel])
	GV = np.array([p['g'] for p in sel])
	DV = np.array([p['d'] for p in sel])
	BID = np.array([p['bid'] for p in sel])
	ASK = np.array([p['ask'] for p in sel])
	grps = sorted({(p['exp'].toordinal(), p['root']) for p in sel})
	gid = {g: i for i, g in enumerate(grps)}
	GRP = np.array([gid[p['exp'].toordinal(), p['root']] for p in sel])
	s_ref = subyacente_implicito(spot, K, GRP, SG, BID, ASK)
	if s_ref is None or not np.isfinite(s_ref) or abs(s_ref / spot - 1) > 0.05:
		s_ref = spot
	IVU = iv_otm(K, GRP, SG, IV, s_ref)
	iv_s = iv_spot(K, DTE, IVU, s_ref)
	T_map = {}
	for gi in np.unique(GRP):
		mk = GRP == gi
		t = calibrar_t(s_ref, IVU[mk], GV[mk], DV[mk], SG[mk] > 0)
		T_map[gi] = t if t is not None and 1e-06 < t < 0.1 else max(int(DTE[mk][0]), 0.5) / 252.0
	S_ = IVU * np.sqrt(np.array([T_map[gi] for gi in GRP]))
	if not (np.isfinite(S_).all() and (S_ > 0).all()):
		log(f'Datos corruptos (IV/T) en {ticker}.')
		return None

	def gamma_modelo(precio):
		p = np.asarray(precio, dtype=float)
		d1n = np.log(p[:, None] / K[None, :]) / S_[None, :] + 0.5 * S_[None, :]
		return _phi(d1n) / (p[:, None] * S_[None, :])

	def curva(precios):
		p = np.asarray(precios, dtype=float)
		return (gamma_modelo(p) * (OI * SG * MULT_CONTRATO)[None, :]).sum(axis=1) * p ** 2 * PCT_MOV
	gex_i = gamma_modelo([s_ref])[0] * OI * SG * (MULT_CONTRATO * s_ref ** 2 * PCT_MOV)
	net_gex = float(gex_i.sum())
	ks = np.unique(K)
	idx_k = np.searchsorted(ks, K)
	es_c = SG > 0
	gc, gneg = (np.zeros(len(ks)), np.zeros(len(ks)))
	np.add.at(gc, idx_k[es_c], gex_i[es_c])
	np.add.at(gneg, idx_k[~es_c], gex_i[~es_c])
	gp = -gneg
	cw, pw = _resolver_muros(ks, gc, gp)
	net_cw = float(gc[int(np.searchsorted(ks, cw))] - gp[int(np.searchsorted(ks, cw))]) if cw is not None else None
	net_pw = float(gc[int(np.searchsorted(ks, pw))] - gp[int(np.searchsorted(ks, pw))]) if pw is not None else None
	flip = None
	if len(ks) > 1:
		v = curva(ks)
		a, b = (v[:-1], v[1:])
		raices = []
		for i in np.where((a < 0) & (b >= 0) | (a > 0) & (b <= 0))[0]:
			lo, hi, flo = (ks[i], ks[i + 1], v[i])
			for _ in range(60):
				mid = 0.5 * (lo + hi)
				fm = curva([mid])[0]
				if fm == 0:
					lo = hi = mid
					break
				if fm * flo > 0:
					lo, flo = (mid, fm)
				else:
					hi = mid
			raices.append(0.5 * (lo + hi))
		if raices:
			flip = float(min(raices, key=lambda x: abs(x - spot)))
	net_flip = float(gc[int(np.argmin(np.abs(ks - flip)))] - gp[int(np.argmin(np.abs(ks - flip)))]) if flip is not None else None
	retraso = (pd.Timestamp(ahora).tz_convert(NYSE_TZ) - ts_dato).total_seconds() / 60 if ts_dato is not None else None
	fresco = retraso is not None and 0 <= retraso <= DATO_MAX_RETRASO_MIN and (abre is None or ts_dato >= abre)
	return {'ticker': ticker, 'dte': rango_dte, 'spot': spot, 'iv_spot': iv_s, 'maximo': maximo, 'minimo': minimo, 'call_wall': cw, 'put_wall': pw, 'net_cw': net_cw, 'net_pw': net_pw, 'flip': flip, 'net_flip': net_flip, 'net_gex': net_gex, 'retraso': retraso, 'fresco': fresco, 'ts_dato': ts_dato}

def _lineas_niveles(r):
	cw = f"${r['call_wall']:.2f}" if r['call_wall'] is not None else 'N/A'
	pw = f"${r['put_wall']:.2f}" if r['put_wall'] is not None else 'N/A'
	fl = f"${r['flip']:.2f}" if r['flip'] is not None else 'N/A'
	if r.get('net_cw') is not None:
		cw += f" ({_fm(r['net_cw'])})"
	if r.get('net_pw') is not None:
		pw += f" ({_fm(r['net_pw'])})"
	if r.get('net_flip') is not None:
		fl += f" ({_fm(r['net_flip'])})"
	gamma_txt = '🟢 Gamma positivo' if r['net_gex'] > 0 else '🔴 Gamma negativo' if r['net_gex'] < 0 else '⚪ Gamma neutro'
	iv_txt = f" (IV: {r['iv_spot'] * 100:.1f}%)" if r.get('iv_spot') is not None else ''
	return (cw, pw, fl, gamma_txt, iv_txt)

def formatear_preapertura(resultados, ahora_ny, fecha_ref, fecha_plan):
	lineas = ['<b>GEX Monitor v17.1 · PLAN PRE-APERTURA</b>', f'Día: {fecha_plan:%Y-%m-%d}', f'Referencia: cierre {fecha_ref:%Y-%m-%d}', '']
	for r in resultados:
		if r.get('maximo') is None or r.get('minimo') is None or r.get('iv_spot') is None:
			continue
		cw, pw, fl, gamma_txt, iv_txt = _lineas_niveles(r)
		movimiento = r['spot'] * r['iv_spot'] / np.sqrt(252.0)
		pct = movimiento / r['spot'] * 100.0
		lineas.append(f"<b>Ticker: {r['ticker']}</b>\nDTE: {r['dte']}\nMáx/Mín anterior: ${r['maximo']:.2f} - ${r['minimo']:.2f}\n\nNet GEX:\n{_fm(r['net_gex'])}\n{gamma_txt}\n\n🟩 Call wall: {cw}\n🟥 Put wall: {pw}\n🟧 Spot: ${r['spot']:.2f}{iv_txt}\n🟦 Flip: {fl}\n\n📏 Rango esperado: ±${movimiento:.2f} ({pct:.2f}%)")
	return '\n\n'.join(lineas) if len(lineas) > 4 else None

def formatear_mensaje(resultados, ahora_ny, sin_datos=None):
	sin_datos = sin_datos or []
	if not resultados and (not sin_datos):
		return None
	lineas = ['<b>GEX Monitor v17.1</b>', f'Día: {ahora_ny:%Y-%m-%d}', f'Hora: {ahora_ny:%H:%M} NY', '']
	hay_disputa = False
	for r in resultados:
		cw, pw, fl, gamma_txt, iv_txt = _lineas_niveles(r)
		if r['net_cw'] is not None and r['net_cw'] < 0:
			cw += ' ⚠️'
			hay_disputa = True
		if r['net_pw'] is not None and r['net_pw'] > 0:
			pw += ' ⚠️'
			hay_disputa = True
		niveles = [(r['call_wall'], 3, f'🟩 Call wall: {cw}'), (r['spot'], 2, f"🟧 Spot: ${r['spot']:.2f}{iv_txt}"), (r['flip'], 1, f'🟦 Flip: {fl}'), (r['put_wall'], 0, f'🟥 Put wall: {pw}')]
		niveles.sort(key=lambda x: (x[0] is not None, x[0] if x[0] is not None else 0.0, x[1]), reverse=True)
		mm_txt = f"Máx/Mín día: ${r['maximo']:.2f} - ${r['minimo']:.2f}\n" if r.get('maximo') is not None and r.get('minimo') is not None else ''
		bloque = f"<b>Ticker: {r['ticker']}</b>\nDTE: {r['dte']}\n{mm_txt}\nNet GEX:\n{_fm(r['net_gex'])}\n{gamma_txt}\n\n" + '\n'.join((x[2] for x in niveles)) + '\n'
		if not r['fresco']:
			ret = _txt_retraso(r['retraso']) if r['retraso'] is not None else '?'
			bloque += f'⚠️ Dato no actualizado (retraso {ret})\n'
		lineas.append(bloque)
	if sin_datos:
		lineas.append(f"⚠️ Sin datos actualizados: {', '.join(sin_datos)}\n")
	if hay_disputa:
		lineas.append('⚠️ Muro disputado: en ese strike domina el lado contrario.')
	return '\n'.join(lineas).strip()

def enviar_telegram(mensaje, reintentos=3):
	if not TOKEN:
		log('Falta configurar el secreto TELEGRAM_TOKEN de GitHub.')
		return False
	url = f'https://api.telegram.org/bot{TOKEN}/sendMessage'
	for parte in [mensaje[i:i + 4000] for i in range(0, len(mensaje), 4000)]:
		for i in range(reintentos):
			try:
				r = requests.post(url, json={'chat_id': CHAT_ID, 'text': parte, 'parse_mode': 'HTML', 'disable_web_page_preview': True}, timeout=20)
				r.raise_for_status()
				break
			except requests.RequestException as e:
				log(f'Error Telegram (intento {i + 1}): {e}')
				if i == reintentos - 1:
					return False
				time.sleep(2 * (i + 1))
	return True

def main():
	forzar = '--forzar' in sys.argv
	ahora_ny = pd.Timestamp.now(tz=NYSE_TZ)
	estado = estado_sesion(ahora_ny)
	preapertura = estado == 'pre'
	if ENVIAR_SOLO_EN_SESION and estado == 'cierre' and (not forzar):
		log(f"Sesión NY en estado '{estado}'. Se omite envío.")
		return
	fecha_plan = _dia_nyse_siguiente(ahora_ny.date()) if preapertura and (not _es_dia_nyse(ahora_ny.date())) else ahora_ny.date()
	fecha_ref = _dia_nyse_anterior(fecha_plan) if preapertura else None
	ahora_calculo = ahora_ny if _es_dia_nyse(ahora_ny.date()) else pd.Timestamp(fecha_plan, tz=NYSE_TZ) + pd.Timedelta(hours=9, minutes=29)
	resultados, sin_datos = ([], [])
	for idx, ticker in enumerate(TICKERS):
		res = calcular_gex(ticker, TARGET_DTE, ahora=ahora_calculo)
		if res is None:
			sin_datos.append(ticker)
		elif preapertura:
			ts = res.get('ts_dato')
			if ts is None or ts.date() != fecha_ref:
				sin_datos.append(ticker)
			else:
				resultados.append(res)
		else:
			resultados.append(res)
		if idx < len(TICKERS) - 1:
			time.sleep(1.5)
	if preapertura:
		validos = [r for r in resultados if r.get('maximo') is not None and r.get('minimo') is not None and (r.get('iv_spot') is not None)]
		if not validos:
			log('No hay datos verificables de la última sesión para el plan preapertura.')
			return
		mensaje = formatear_preapertura(validos, ahora_ny, fecha_ref, fecha_plan)
		n_enviados = len(validos)
	else:
		if not resultados:
			log('Sin resultados válidos de Cboe.')
			sys.exit(1)
		if not forzar:
			frescos = [r for r in resultados if r['fresco']]
			sin_datos += [r['ticker'] for r in resultados if not r['fresco']]
			if not frescos:
				log('Datos de Cboe no actualizados. Se omite envío.')
				return
			resultados = frescos
		if sin_datos:
			log(f"Sin datos actualizados para: {', '.join(sin_datos)}")
		mensaje = formatear_mensaje(resultados, ahora_ny, sin_datos)
		n_enviados = len(resultados)
	if mensaje and enviar_telegram(mensaje):
		log(f'Reporte enviado a {CHAT_ID} ({n_enviados} tickers).')
	else:
		log('No se pudo enviar el reporte a Telegram.')
		sys.exit(1)
if __name__ == '__main__':
	main()
