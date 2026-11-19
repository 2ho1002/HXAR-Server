"""냉매측(R-600a 응축) 계산 · 읽기.

- 열 이름은 HXAR_Launch\\ref_columns.json(대응표)에서만 정한다. 샘플 파일이 오면 그 파일만 고친다.
- 물성은 CoolProp. 화면은 계산하지 않고 export_data.py가 여기서 만든 값만 hx_data.js의 refs · ref_runs로 내보낸다.
- 물측 코드(export_data.read_run · ar_manager)는 이 모듈을 쓰지 않는다. CoolProp이 없거나 대응표가 깨져도 물측은 그대로 돈다.

계산 (설계 문서 3절)
  P_in, P_out  : 절대압 kPa (대응표 '압력기준'이 게이지면 대기압을 더함)
  T_sat        : 입구 압력의 포화온도 = 응축온도 (ITD 기준)
  SH_in        : 입구 과열도 = Tr_in − T_sat(P_in)
  SC_out       : 출구 과냉도 = T_sat(P_out) − Tr_out
  Q_r          : ṁ_r · (h(P_in, Tr_in) − h(P_out, Tr_out))   (입구 과열 · 출구 과냉일 때만)
  dP_r         : 차압계 열이 있으면 그 값, 없으면 P_in − P_out
  Q_air        : 대응표 Q_air 열, 없으면 습공기 물성(CoolProp HAPropsSI)으로 CMM · 공기 온도에서 계산
  EB           : (Q_air − Q_r) / Q_avg × 100,  Q_avg = (Q_air + Q_r) / 2
  ITD, Q/ITD   : T_sat − Ta_in,  Q_avg / ITD
  HTC_r        : Q_r / (A_i · (T_sat_avg − T_wall))   — 대응표 '시료형상'의 A_i와 T_wall 열이 둘 다 있을 때만, 아니면 null
"""
import json
import re
import statistics as st
from pathlib import Path

REF_DIR = '냉매측'
COLS_FILE = 'ref_columns.json'
REG_FILE = 'refs.json'

# 시료 (설계 문서 「시험용 응축기 사양」). 키 = 냉매측\ 아래 폴더 이름
SAMPLES = [
    dict(키='MCU460', 이름='MCU460', W=154.8, H=130, D=81.3, 핀='louver', 별칭=['MCU460', 'MCU']),
    dict(키='Wire', 이름='Wire (6 row 7 col)', W=154.8, H=130, D=81.3, 핀='wire', 별칭=['WIRE']),
    dict(키='MC', 이름='MC (flat)', W=460, H=139, D=16, 핀='louver', 별칭=['MC']),
    dict(키='MCS60', 이름='MCS60', W=149, H=159, D=60, 핀='louver', 별칭=['MCS60']),
    dict(키='Skiving', 이름='MCS Skiving', W=147, H=160, D=25, 핀='skived wavy', 별칭=['SKIVING', 'SKIV']),
    dict(키='Spiral8', 이름='Spiral (8 row)', W=161, H=140, D=167, 핀='L-footed spiral', 별칭=['SPIRAL8', 'SPIRAL_8', 'SP8']),
    dict(키='Spiral21', 이름='Spiral (1 row 21 col)', W=497, H=200, D=21.2, 핀='L-footed spiral', 별칭=['SPIRAL21', 'SPIRAL_21', 'SP21']),
    dict(키='MCS25', 이름='MCS25', W=140, H=154, D=25, 핀='', 별칭=['MCS25'], 미수령=True),
]
SAMPLE_KEYS = [s['키'] for s in SAMPLES]

UNIT = {   # (키 종류, 단위) → 기준 단위로 바꾸는 함수
    'g/s': lambda v: v, 'kg/s': lambda v: v * 1000, 'kg/h': lambda v: v / 3.6, 'g/min': lambda v: v / 60,
    'kPa': lambda v: v, 'bar': lambda v: v * 100, 'MPa': lambda v: v * 1000, 'Pa': lambda v: v / 1000, 'psi': lambda v: v * 6.894757,
    '°C': lambda v: v, 'C': lambda v: v, 'K': lambda v: v - 273.15,
    'm3/min': lambda v: v, 'm3/h': lambda v: v / 60, 'm3/s': lambda v: v * 60,
    'W': lambda v: v, 'kW': lambda v: v * 1000,
    'hPa': lambda v: v, '%': lambda v: v, 'LPM': lambda v: v, '': lambda v: v,
}
UNIT_AIR_DP = {'Pa': lambda v: v, 'kPa': lambda v: v * 1000, 'mmAq': lambda v: v * 9.80665, 'mmH2O': lambda v: v * 9.80665}
UNIT_PATM = {'hPa': lambda v: v, 'kPa': lambda v: v * 10, 'Pa': lambda v: v / 100, 'bar': lambda v: v * 1000, 'mbar': lambda v: v}


def num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def load_cols(prog_dir):
    """대응표. 없거나 깨졌으면 None (냉매측 판정 · 계산을 하지 않음)."""
    try:
        return json.loads((Path(prog_dir) / COLS_FILE).read_text(encoding='utf-8'))
    except Exception:
        return None


def _n(s):
    """열 이름 비교용: 공백 · 대소문자 · ° 무시."""
    return re.sub(r'\s+', '', str(s or '')).replace('°', '').lower()


def cands(cols, key):
    return [_n(x) for x in ((cols or {}).get('열', {}).get(key, {}).get('후보') or [])]


# ───────────── 파일 읽기 ─────────────
def read_book(p, cols, max_rows=None):
    """→ dict(info, header, rows, sheet). 열 이름 줄 = 대응표 후보가 가장 많이 맞는 줄 (첫 40줄 안)."""
    import openpyxl
    wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
    try:
        names = wb.sheetnames
        info = {}
        isn = next((s for s in names if _n(s) in [_n(x) for x in (cols.get('정보시트', {}).get('후보') or [])]), None)
        if isn:
            for r in wb[isn].iter_rows(max_col=2, values_only=True):
                if r and r[0] is not None:
                    info[str(r[0]).strip()] = r[1] if len(r) > 1 else None
        dsn = next((s for s in names if _n(s) in [_n(x) for x in (cols.get('데이터시트', {}).get('후보') or [])]), None) or \
            next((s for s in names if s != isn), names[0])
        allc = {c for k in cols.get('열', {}) for c in cands(cols, k)}
        rows = []
        for i, r in enumerate(wb[dsn].iter_rows(values_only=True)):
            rows.append(r)
            if max_rows and i >= max_rows:
                break
    finally:
        wb.close()
    best, hi = 0, None
    for i, r in enumerate(rows[:40]):
        k = sum(1 for x in (r or ()) if _n(x) in allc)
        if k > best:
            best, hi = k, i
    header = [str(x).strip() if x is not None else '' for x in rows[hi]] if hi is not None else []
    data = rows[hi + 1:] if hi is not None else []
    return dict(info=info, header=header, rows=data, sheet=dsn)


def col_index(book, cols, key):
    hn = [_n(h) for h in book['header']]
    for c in cands(cols, key):
        if c in hn:
            return hn.index(c)
    return None


def col_values(book, cols, key):
    j = col_index(book, cols, key)
    if j is None:
        return None
    return [r[j] for r in book['rows'] if r and j < len(r) and num(r[j]) is not None]


def info_value(book, cols, key):
    ik = {_n(k): v for k, v in book['info'].items()}
    for c in cands(cols, key):
        if c in ik:
            return ik[c]
    return None


def has_info_key(book, cols, key):
    ik = {_n(k) for k in book['info']}
    return any(c in ik for c in cands(cols, key))


# ───────────── 시료 · 조건 ─────────────
def sample_of(text):
    """글자 → 시료 키 (긴 별칭부터, 앞뒤가 영문자가 아닌 곳만)."""
    t = re.sub(r'[\s\-()]+', '_', str(text or '')).upper()
    al = sorted(((a, s['키']) for s in SAMPLES for a in s['별칭']), key=lambda x: -len(x[0]))
    for a, k in al:
        if re.search(rf'(?<![A-Z]){re.escape(a)}(?![A-Z])', t):
            return k
    return None


def nearest(v, grid, tol):
    if num(v) is None or not grid:
        return None
    g = min(grid, key=lambda x: abs(x - v))
    return g if abs(g - v) <= tol else None


def _f(v):
    try:
        return float(str(v).split()[0])
    except Exception:
        return None


# ───────────── 물성 ─────────────
def _cp():
    import CoolProp.CoolProp as CP
    return CP


def tsat(P_kPa, fluid):
    return _cp().PropsSI('T', 'P', P_kPa * 1000, 'Q', 0, fluid) - 273.15


def h_pt(P_kPa, T_C, fluid):
    return _cp().PropsSI('H', 'P', P_kPa * 1000, 'T', T_C + 273.15, fluid)


def q_air_moist(cmm, ta_in, ta_out, patm_hpa, rh):
    """습공기: 입구 상태의 건공기 질량유량 × (h_out − h_in), 절대습도 일정."""
    HA = _cp().HAPropsSI
    P = patm_hpa * 100
    Ti, To, R = ta_in + 273.15, ta_out + 273.15, rh / 100
    vda = HA('Vda', 'T', Ti, 'P', P, 'R', R)
    W = HA('W', 'T', Ti, 'P', P, 'R', R)
    hi = HA('H', 'T', Ti, 'P', P, 'W', W)
    ho = HA('H', 'T', To, 'P', P, 'W', W)
    return cmm / 60 / vda * (ho - hi)


def calc(a, cols, sample=None):
    """평균값 a(기준 단위) → 냉매측 결과. 계산 못 한 값은 None, 이유는 '메모'에."""
    fluid = cols.get('CoolProp이름') or 'IsoButane'
    memo = []
    out = {}
    P_in, P_out = a.get('P_in'), a.get('P_out')
    out.update(P_in=P_in, P_out=P_out)
    try:
        T_si = tsat(P_in, fluid) if num(P_in) else None
        T_so = tsat(P_out, fluid) if num(P_out) else None
    except Exception as e:
        T_si = T_so = None
        memo.append(f'포화온도 계산 실패 ({e})')
    out.update(T_sat=T_si, T_sat_out=T_so)
    Tri, Tro = a.get('Tr_in'), a.get('Tr_out')
    SH = Tri - T_si if num(Tri) is not None and T_si is not None else None
    SC = T_so - Tro if num(Tro) is not None and T_so is not None else None
    out.update(SH_in=SH, SC_out=SC)
    h_in = h_out = None
    try:
        if SH is not None and SH > 0.3:
            h_in = h_pt(P_in, Tri, fluid)
        elif SH is not None:
            memo.append(f'입구 과열 부족 ({SH:.1f} K) — 입구 엔탈피 결정 불가')
        if SC is not None and SC > 0.3:
            h_out = h_pt(P_out, Tro, fluid)
        elif SC is not None:
            memo.append(f'출구 과냉 부족 ({SC:.1f} K) — 출구가 이상 영역일 수 있음')
    except Exception as e:
        memo.append(f'엔탈피 계산 실패 ({e})')
    m = a.get('m_r')
    Q_r = m / 1000 * (h_in - h_out) if num(m) is not None and h_in is not None and h_out is not None else None
    out.update(h_in=h_in / 1000 if h_in else None, h_out=h_out / 1000 if h_out else None, Q_r=Q_r)
    out['상태'] = ('과열 → 과냉' if h_in is not None and h_out is not None else '불완전')
    dP = a.get('dP_r')
    out['dP_r'] = dP if num(dP) is not None else (P_in - P_out if num(P_in) is not None and num(P_out) is not None else None)
    out['dP_r_src'] = '차압계' if num(dP) is not None else 'P_in − P_out'
    Qa = a.get('Q_air')
    out['Q_air_src'] = '로거 Q_air'
    if num(Qa) is None:
        try:
            Qa = q_air_moist(a['CMM'], a['Ta_in'], a['Ta_out'], a.get('Patm') or 1013.25, a.get('RH') if num(a.get('RH')) is not None else 50)
            out['Q_air_src'] = '습공기 물성 계산' + ('' if num(a.get('RH')) is not None else ' (RH 50 % 가정)')
        except Exception as e:
            Qa = None
            out['Q_air_src'] = f'계산 실패 ({e})'
    out['Q_air'] = Qa
    if Qa is not None and Q_r is not None:
        Qv = (Qa + Q_r) / 2
        out.update(Q_avg=Qv, EB=(Qa - Q_r) / Qv * 100 if Qv else None)
    else:
        out.update(Q_avg=None, EB=None)
    ITD = T_si - a['Ta_in'] if T_si is not None and num(a.get('Ta_in')) is not None else None
    out.update(ITD=ITD, QITD=out['Q_avg'] / ITD if out['Q_avg'] is not None and ITD else None)
    Ai = ((cols.get('시료형상') or {}).get(sample) or {}).get('A_i_m2') if sample else None
    Tw = a.get('T_wall')
    if Q_r is not None and num(Ai) and num(Tw) is not None and T_si is not None and T_so is not None:
        out['HTC_r'] = Q_r / (Ai * ((T_si + T_so) / 2 - Tw))
        out['HTC_r_why'] = ''
    else:
        out['HTC_r'] = None
        out['HTC_r_why'] = '; '.join(x for x in ('형상값(A_i) 없음' if not num(Ai) else '', '벽 온도 열 없음' if num(Tw) is None else '',
                                                 'Q_r 없음' if Q_r is None else '') if x)
    out['메모'] = memo
    return out


VAL_KEYS = ['m_r', 'P_in', 'P_out', 'dP_r', 'Tr_in', 'Tr_out', 'Ta_in', 'Ta_out', 'CMM', 'dP_air', 'Q_air', 'Patm', 'RH', 'T_wall']


def averages(book, cols):
    """대응표의 각 열 → 평균(기준 단위). 압력은 절대압으로."""
    C = cols.get('열', {})
    a, n = {}, 0
    for k in VAL_KEYS:
        v = col_values(book, cols, k)
        if not v:
            a[k] = None
            continue
        n = max(n, len(v))
        u = C.get(k, {}).get('단위', '')
        conv = UNIT_AIR_DP.get(u) if k == 'dP_air' else UNIT_PATM.get(u) if k == 'Patm' else UNIT.get(u)
        if conv is None:
            raise ValueError(f"{k}: 모르는 단위 '{u}'")
        a[k] = conv(st.mean(v))
    patm_kpa = (a.get('Patm') or 1013.25) / 10
    for k in ('P_in', 'P_out'):
        base = C.get(k, {}).get('압력기준', '미정')
        if a.get(k) is None:
            continue
        if base == '게이지':
            a[k] += patm_kpa
        elif base != '절대':
            raise ValueError(f"{k}: 압력기준이 '{base}' (ref_columns.json에서 '게이지' 또는 '절대'로 정해야 함)")
    a['N'] = n
    return a


def read_ref_run(p, cols, hint_sample=None):
    """냉매측 파일 하나 → run dict. 필수 열이 없으면 ValueError."""
    p = Path(p)
    book = read_book(p, cols)
    miss = [k for k, c in cols.get('열', {}).items() if c.get('필수') and col_index(book, cols, k) is None]
    if miss:
        raise ValueError('필수 열 없음: ' + ', '.join(miss))
    a = averages(book, cols)
    G = cols.get('격자', {})
    fn = p.stem

    def setp(key, rx, grid, meas, tol):
        v = info_value(book, cols, key)
        if _f(v) is None:
            vs = col_values(book, cols, key)
            v = st.mean(vs) if vs else None
        v = _f(v)
        if v is None:
            m = re.search(rx, fn)
            v = float(m.group(1)) if m else None
        if v is None:
            v = nearest(meas, grid, tol)
        return nearest(v, grid, tol) if v is not None and nearest(v, grid, tol) is not None else v

    sample = sample_of(info_value(book, cols, '시료')) or hint_sample or sample_of(fn)
    Ta = setp('공기온도', r'_T(\d+(?:\.\d+)?)(?![\d.])', G.get('공기온도', []), a.get('Ta_in'), 2.5)
    Ts_meas = None
    try:
        Ts_meas = tsat(a['P_in'], cols.get('CoolProp이름') or 'IsoButane')
    except Exception:
        pass
    Tc = setp('응축온도', r'_Tc(\d+(?:\.\d+)?)', G.get('응축온도', []), Ts_meas, 1.5)
    Gs = setp('냉매유량', r'_G(\d+(?:\.\d+)?)', G.get('냉매유량', []), a.get('m_r'), 0.05)
    r = calc(a, cols, sample)
    r.update({k: a.get(k) for k in ('m_r', 'Tr_in', 'Tr_out', 'Ta_in', 'Ta_out', 'CMM', 'dP_air', 'RH', 'Patm', 'T_wall', 'N')})
    rid = info_value(book, cols, '시료')
    r.update(시료=sample, 공기온도=Ta, 응축온도=Tc, 냉매유량=Gs, 냉매=info_value(book, cols, '냉매이름') or cols.get('냉매', 'R-600a'),
             시료원문=str(rid) if rid is not None else None, 파일=p.name, 시작=str(book['info'].get('기록 시작') or ''))
    return r


def std_name(r, n=1):
    g = lambda v: f'{v:g}' if isinstance(v, (int, float)) else str(v)
    return f"{r['시료']}_T{g(r['공기온도'])}_Tc{g(r['응축온도'])}_G{g(r['냉매유량'])}" + (f'_재측정{n}' if n > 1 else '') + '.xlsx'


def std_dir(data_dir, r):
    g = lambda v: f'{v:g}' if isinstance(v, (int, float)) else str(v)
    return Path(data_dir) / REF_DIR / r['시료'] / f"T{g(r['공기온도'])}_Tc{g(r['응축온도'])}"


# ───────────── 내보내기 (export_data가 부름) ─────────────
def _rnd(v, d):
    return round(v, d) if num(v) is not None else v


ROUND = dict(m_r=4, P_in=2, P_out=2, dP_r=3, Tr_in=2, Tr_out=2, Ta_in=2, Ta_out=2, CMM=4, dP_air=2, Q_air=2, Q_r=2, Q_avg=2,
             EB=2, ITD=2, QITD=3, T_sat=2, T_sat_out=2, SH_in=2, SC_out=2, h_in=2, h_out=2, HTC_r=1, RH=1, Patm=1, T_wall=2)


STD_RE = re.compile(r'^([A-Za-z0-9]+)_T[0-9.]+_Tc[0-9.]+_G[0-9.]+(?:_재측정\d+)?\.xlsx$')


def is_std(data_dir, p):
    """정리된 위치 · 이름: 냉매측\\<시료>\\T<공기>_Tc<응축>\\<시료>_T<공기>_Tc<응축>_G<유량>[_재측정n].xlsx"""
    parts = Path(p).relative_to(Path(data_dir) / REF_DIR).parts
    m = STD_RE.match(Path(p).name)
    return bool(len(parts) == 3 and parts[0] in SAMPLE_KEYS and m and m.group(1) == parts[0])


LIMITS_FILE = 'ref_limits.json'
JUDGE_KEYS = ['응축온도', '공기온도', '냉매유량', '입구과열도', '풍량', 'EB']


def load_limits(prog_dir):
    """목표 대비 허용 범위 (HXAR_Launch\\ref_limits.json). 없으면 {} → 판정 안 함."""
    try:
        return json.loads((Path(prog_dir) / LIMITS_FILE).read_text(encoding='utf-8'))
    except Exception:
        return {}


def judge(r, lim):
    """run 하나 → 판정 dict. True = 허용 안(적합), False = 벗어남, None = 값 · 기준이 없어 판정 안 함.
    전체 = 판정한 항목이 모두 True면 True, 하나라도 False면 False, 판정한 항목이 없으면 None."""
    def ab(meas, target, tol):
        return None if num(meas) is None or num(target) is None or num(tol) is None else abs(meas - target) <= tol + 1e-9

    def pc(meas, target, tol):
        return None if num(meas) is None or not num(target) or num(tol) is None else abs(meas - target) / abs(target) * 100 <= tol + 1e-9
    L = lim or {}
    g = lambda k, f: (L.get(k) or {}).get(f)
    out = {
        '응축온도': ab(r.get('T_sat'), r.get('응축온도'), g('응축온도', '허용')),
        '공기온도': ab(r.get('Ta_in'), r.get('공기온도'), g('공기온도', '허용')),
        '냉매유량': pc(r.get('m_r'), r.get('냉매유량'), g('냉매유량', '허용_pct')),
        '입구과열도': ab(r.get('SH_in'), g('입구과열도', '목표'), g('입구과열도', '허용')),
        '풍량': pc(r.get('CMM'), g('풍량', '목표'), g('풍량', '허용_pct')),
        'EB': None if num(r.get('EB')) is None or num(g('EB', '허용_pct')) is None else abs(r['EB']) <= g('EB', '허용_pct') + 1e-9,
    }
    v = [x for x in out.values() if x is not None]
    out['전체'] = (all(v) if v else None)
    return out


# 화면의 '허용 범위 설정' 창에서 바꿀 수 있는 값 (키, 칸) → (최소, 최대). 이 밖의 키는 받지 않는다
LIMIT_FIELDS = {
    ('응축온도', '허용'): (0, 10), ('공기온도', '허용'): (0, 10), ('냉매유량', '허용_pct'): (0, 100),
    ('입구과열도', '목표'): (0, 50), ('입구과열도', '허용'): (0, 10), ('풍량', '목표'): (0, 100),
    ('풍량', '허용_pct'): (0, 100), ('EB', '허용_pct'): (0, 100),
}


def validate_limits(obj):
    """화면에서 보낸 허용 범위 → (깨끗한 dict, None) 또는 (None, 이유). 정해진 키만 · 숫자 · 범위 안만 받는다."""
    import math
    if not isinstance(obj, dict):
        return None, '형식이 맞지 않습니다'
    keys = {k for k, _ in LIMIT_FIELDS}
    extra = set(obj) - keys - {'확정'}
    if extra:
        return None, '모르는 항목: ' + ', '.join(sorted(map(str, extra)))[:80]
    if not isinstance(obj.get('확정'), bool):
        return None, '확정 값이 없습니다'
    out = {'확정': obj['확정']}
    for k in keys:
        sec = obj.get(k)
        fields = {f for kk, f in LIMIT_FIELDS if kk == k}
        if not isinstance(sec, dict) or set(sec) != fields:
            return None, f'{k} 항목이 맞지 않습니다'
        for f in fields:
            v, (lo, hi) = sec[f], LIMIT_FIELDS[(k, f)]
            if num(v) is None or not math.isfinite(v) or not lo <= v <= hi:
                return None, f'{k} {f}: {lo} – {hi} 사이 숫자'
            out.setdefault(k, {})[f] = round(float(v), 4)
    return out, None


def save_limits(prog_dir, obj, who):
    """허용 범위 저장: 검증 → _구버전/ref_limits_backup_<yyMMdd_HHmm>.json → 임시 파일에 쓰고 바꿔치기.
    설명 · 단위 · 비고는 그대로 두고 값 · 확정 · 수정(시각) · 수정자만 바꾼다."""
    import datetime as dt
    import os
    import shutil
    clean, why = validate_limits(obj)
    if why:
        return dict(ok=False, msg=why)
    prog = Path(prog_dir)
    p = prog / LIMITS_FILE
    cur = load_limits(prog)
    cur['확정'] = clean.pop('확정')
    for k, v in clean.items():
        if not isinstance(cur.get(k), dict):
            cur[k] = {}
        cur[k].update(v)
    now = dt.datetime.now()
    cur['수정'] = now.strftime('%Y-%m-%d %H:%M')
    cur['수정자'] = str(who or '')[:40]
    if p.exists():
        bk = prog / '_구버전'
        bk.mkdir(exist_ok=True)
        b = bk / f'ref_limits_backup_{now:%y%m%d_%H%M}.json'
        if not b.exists():   # 같은 분에 여러 번 저장하면 그 분의 첫 상태를 남긴다
            shutil.copy2(p, b)
    tmp = p.with_name(p.name + '.tmp')
    tmp.write_text(json.dumps(cur, ensure_ascii=False, indent=2) + chr(10), encoding='utf-8')
    os.replace(tmp, p)
    return dict(ok=True, limits=cur)

def ref_files(data_dir, std_only=False):
    base = Path(data_dir) / REF_DIR
    if not base.is_dir():
        return []
    return sorted(p for p in base.rglob('*.xlsx') if not p.name.startswith('~$')
                  and not any(x.startswith('_') for x in p.relative_to(base).parts[:-1])
                  and (not std_only or is_std(data_dir, p)))


def export_refs(data_dir, prog_dir, log=print):
    """→ (refs, ref_runs). refs = 시료 목록 · 대응표 상태, ref_runs = 계산된 run."""
    data_dir, prog_dir = Path(data_dir), Path(prog_dir)
    cols = load_cols(prog_dir)
    ok = bool(cols and cols.get('확정'))
    lim = load_limits(prog_dir)
    files = ref_files(data_dir, std_only=True)
    pend = len(ref_files(data_dir)) - len(files)   # 냉매측 폴더 안 정리 안 된 파일 (확인 필요)
    runs, errs = [], []
    if ok and files:
        cpath = prog_dir / '.ref_cache.json'
        sig_cols = json.dumps(cols, ensure_ascii=False, sort_keys=True)
        try:
            cache = json.loads(cpath.read_text(encoding='utf-8'))
            if cache.get('cols') != sig_cols:
                cache = {}
        except Exception:
            cache = {}
        fc = cache.setdefault('files', {})
        seen = set()
        for p in files:
            rel = str(p.relative_to(data_dir))
            s = p.stat()
            sig = [s.st_size, int(s.st_mtime)]
            seen.add(rel)
            if fc.get(rel, {}).get('sig') != sig:
                parts = p.relative_to(data_dir / REF_DIR).parts
                hint = parts[0] if len(parts) > 1 and parts[0] in SAMPLE_KEYS else None
                try:
                    fc[rel] = dict(sig=sig, run=read_ref_run(p, cols, hint))
                except Exception as e:
                    fc[rel] = dict(sig=sig, err=f'{type(e).__name__}: {e}')
            if fc[rel].get('err'):
                errs.append(dict(파일=rel, 오류=fc[rel]['err']))
                continue
            r = dict(fc[rel]['run'])
            r['폴더'] = str(Path(rel).parent)
            r['재측정'] = int(m.group(1)) if (m := re.search(r'_재측정(\d+)', p.stem)) else 1
            r['판정'] = judge(r, lim)   # 캐시가 아니라 매번 (ref_limits.json을 고치면 바로 반영)
            runs.append({k: _rnd(v, ROUND[k]) if k in ROUND else v for k, v in r.items()})
        for k in [k for k in fc if k not in seen]:
            del fc[k]
        cache['cols'] = sig_cols
        try:
            cpath.write_text(json.dumps(cache, ensure_ascii=False), encoding='utf-8')
        except Exception:
            pass
    cnt = {}
    for r in runs:
        cnt[r.get('시료')] = cnt.get(r.get('시료'), 0) + 1
    refs = dict(냉매=(cols or {}).get('냉매', 'R-600a'), 확정=ok, 격자=(cols or {}).get('격자', {}),
                시료=[dict(키=s['키'], 이름=s['이름'], W=s['W'], H=s['H'], D=s['D'], 핀=s['핀'], 미수령=bool(s.get('미수령')),
                          n=cnt.get(s['키'], 0)) for s in SAMPLES],
                파일=len(files), 대기=pend, 오류=errs[:50])
    if runs or files:
        log(f'냉매측: 파일 {len(files)}개, run {len(runs)}개' + ('' if ok else ' (열 대응 미확정 — 계산 안 함)'))
    return refs, runs
