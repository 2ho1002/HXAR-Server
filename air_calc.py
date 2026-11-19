"""공기측 데이터 정리 (2026-11-18, 임시 표본 = 「5. 스카이빙 공기측 실험 데이터」로 로직 작성).

원본 엑셀은 읽기만 한다. 자동 수신 경로와는 아직 연결하지 않는다.
  python -X utf8 air_calc.py <폴더> [결과.xlsx]

로거 파일 (Wind Tunnel Monitor v5.7 · v5.8, 물측 HXAR와 같은 형식)
  - 시트: 실험정보(조건 · 기록 정보) · raw data(1초 기록, Cycle 열 #1 #2 …) · 요약(사이클별 구간 평균)
  - <실험명>_세션파일.xlsx = 세션 전체(사이클 모두), <실험명>_Ncy.xlsx = N번째 사이클만
  - v5.7의 _2cy · _3cy 요약 시트는 머리줄이 없고 앞 사이클 행이 누적됨 → 요약 시트는 대조에만 쓰고,
    값은 raw data에서 사이클별로 직접 평균한다 (요약과 차이는 '요약대조'로 남김)
  - 실험명은 온도 폴더가 달라도 같을 수 있다 (28C · 30C · 32C 모두 260508_본실험_큐05…) → 세션 = (폴더, 실험명)

정리 순서
  1) 파일 → 사이클: 세션파일의 사이클을 쓰고, 세션파일에 없는 사이클만 Ncy 파일에서 채움
  2) 사이클 값: raw 평균 (공기 입출구 온도 · 풍량 · Q_air · Q_관내 · ΔP_air · 균일도 …) + 판정
  3) 세션 값: 완료 사이클 평균, 반복성 = Q_air (최대 − 최소) / 평균
  4) 조건 (목표 공기온도, 풍량, 관내 유량)마다 대표 세션: 본실험 > 테스트 > 시운전 → 판정 통과 → 최신
"""
import re
import sys
import json
import statistics as st
from pathlib import Path

import openpyxl

NAME_RE = re.compile(r'^(?P<base>(?P<d>\d{6})_(?P<k>[^_]+)_(?:큐)?(?P<q>\d+)(?:_F(?P<F>[0-9.]+))?(?:_W(?P<W>[0-9.]+))?)_(?P<cy>\d+cy|세션파일)\.xlsx$')
KIND_RANK = {'본실험': 3, '테스트': 2, '시운전': 1}
SUM_H = ['구간번호', '시작시각', '종료시각', '지속(s)', 'N', 'Q_air_avg(W)', 'Q_air_min(W)', 'Q_air_max(W)', 'Q_air_std(W)',
         'Q_fluid_avg(W)', 'Q_fluid_min(W)', 'Q_fluid_max(W)', 'Q_fluid_std(W)', 'Tin_air_avg(C)', 'Tout_air_avg(C)', 'dT_air_avg(C)',
         'Tfluid_in_avg(C)', 'Tfluid_out_avg(C)', 'dT_fluid_avg(C)', 'HXdp_avg', 'HXdp_unit', 'EnergyBalance_avg(%)',
         'EnergyErr_avg(%)', 'Post_Uni_avg(%)', 'Pre_Uni_avg(%)']   # v5.8 요약 머리줄 (v5.7 누적 행에는 없음)
# raw 열 → 정리 이름
RAW = {'Tin_air(C)': 'T_ai', 'Tout_air(C)': 'T_ao', 'CMM(m3/min)': 'CMM', 'Vdot(m3/s)': 'Vdot', 'rho_a(kg/m3)': 'rho_a',
       'Cp_a(J/kgK)': 'cp_a', 'W(kg/kg)': 'W_abs', 'RH(%)': 'RH', 'Patm(hPa)': 'Patm', 'Tnz(C)': 'T_nz', 'Nozzle_DP(Pa)': 'dP_nz',
       'Q_air(W)': 'Q_air', 'HX_dP_corrected': 'dP_air', 'HX_dP_raw(Pa)': 'dP_raw', 'HX_dP_offset(Pa)': 'dP_off',
       'T_fluid_in(C)': 'T_wi', 'T_fluid_out(C)': 'T_wo', 'flow_raw': 'LPM', 'mdot(kg/s)': 'mdot_w', 'Q_fluid(W)': 'Q_w_raw',
       'Pre_Uniformity(%)': 'uni_pre', 'Post_Uniformity(%)': 'uni_post', 'Pre_Std': 'pre_sd', 'Post_Std': 'post_sd',
       'Fan_MOUT(%)': 'fan', 'EnergyBalance(%)': 'EB_ratio'}
LIMITS = {   # 초안 (냉매측 ref_limits와 같은 값부터). 확정되면 air_limits.json으로 뺀다
    '공기온도_K': 0.3, '풍량_pct': 3.0, '관내유량_pct': 5.0, 'EB_pct': 5.0, '출구균일도_min': 95.0, '반복성_pct': 2.0,
}


def num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def fnum(v):
    if num(v) is not None:
        return float(v)
    try:
        return float(str(v).split()[0])
    except (TypeError, ValueError, IndexError):
        return None


def mean(xs):
    xs = [x for x in xs if num(x) is not None]
    return st.mean(xs) if xs else None


def sd(xs):
    xs = [x for x in xs if num(x) is not None]
    return st.pstdev(xs) if len(xs) > 1 else (0.0 if xs else None)


# ── 저장 규칙 (2026-11-18, 물측 · 냉매측과 같은 방식) ──
# OneDrive 냉매-공기_HXAR\물-공기 실험 데이터 (26 상반기)\ → 데이터 폴더 공기측\OneDrive 수신\ (ar_manager가 복사)
# → 공기측\<시료>\T<공기>\<풍량> CMM\<시료>_T<공기>_<풍량>CMM_W<관내>_<구분><회차>_<1cy|세션파일>.xlsx (등록부 airs.json)
# 원본은 _받은 원본\<yyMMdd>\공기측\<같은 경로>, 로거 형식이 아니거나 trash 폴더 파일은 공기측\_보류\<같은 경로>
AIR_DIR, AIR_INBOX = '공기측', 'OneDrive 수신'
SAMPLE_RX = [(r'spiral.*\b21\b|spiral\D*21', 'Spiral21'), (r'spiral\D*8\s*row|spiral\s*\(?\s*8\b', 'Spiral8'), (r'skiv', 'Skiving'), (r'mcs\s*25', 'MCS25'),
             (r'mcs\s*(louvered\s*)?\(?60|louvered', 'MCS60'), (r'mcu', 'MCU460'), (r'wire', 'Wire'), (r'\bmc\s*\(?flat', 'MC')]
SKIP_RE = re.compile(r'trash', re.I)   # 폴더 이름에 trash가 있으면 가져오지 않음
STD_RE = re.compile(r'^(?P<base>(?P<s>[A-Za-z0-9]+)_T(?P<T>[0-9.]+)_(?P<F>[0-9.]+)CMM_W(?P<W>[0-9.]+|NA)_(?P<k>[^_\d]+)(?P<n>\d+))'
                    r'_(?P<cy>\d+cy|세션파일|raw\d*)\.xlsx$')


def sample_of(*texts):
    """폴더 이름 · 실험정보 열교환기 종류 → 시료 키 (ref_calc.SAMPLES 키와 같음)."""
    for t in texts:
        for rx, k in SAMPLE_RX:
            if t and re.search(rx, str(t), re.I):
                return k
    return None


def gT(v):
    return f'{round(float(v), 2):g}'


def gC(v):   # 풍량 폴더 · 이름: 1 → 1.0, 0.45 → 0.45 (물측 '1.0 CMM'과 같은 모양)
    s = f'{round(float(v), 3):g}'
    return s if '.' in s else s + '.0'


def std_head(sample, t):
    return f"{sample}_T{gT(t['T'])}_{gC(t['CMM'])}CMM_W{gT(t['LPM']) if t.get('LPM') is not None else 'NA'}"


def std_dir(sample, t):
    return Path(AIR_DIR) / sample / f"T{gT(t['T'])}" / f"{gC(t['CMM'])} CMM"


def parse_name(name):
    m = NAME_RE.match(name)
    if not m:
        m = STD_RE.match(name)
        if not m:
            return None
        g = m.groupdict()
        return dict(base=g['base'], 날짜=None, 구분=g['k'], 큐=int(g['n']), F=fnum(g['F']), W=fnum(g['W']), 시료=g['s'], T=fnum(g['T']),
                    사이클=int(g['cy'][:-2]) if g['cy'].endswith('cy') else None, 세션파일=g['cy'] == '세션파일', 표준=True)
    g = m.groupdict()
    return dict(base=g['base'], 날짜=g['d'], 구분=g['k'], 큐=int(g['q']), F=fnum(g['F']), W=fnum(g['W']),
                사이클=None if g['cy'] == '세션파일' else int(g['cy'][:-2]), 세션파일=g['cy'] == '세션파일')


def parse_dirs(parts):
    """폴더 이름 → 목표 공기온도 · 풍량 · 관내 유량 (있으면)."""
    o = {}
    for part in parts:
        if m := re.fullmatch(r'([0-9.]+)\s*C', part):
            o['T'] = float(m.group(1))
        elif m := re.fullmatch(r'([0-9.]+)\s*CMM', part):
            o['CMM'] = float(m.group(1))
        elif m := re.fullmatch(r'([0-9.]+)\s*LPM', part):
            o['LPM'] = float(m.group(1))
    return o


def read_book(p):
    """엑셀 하나 → 실험정보, raw 사이클별 행, 요약 행(사이클 번호 → dict)."""
    wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
    try:
        info = {r[0]: r[1] for r in wb['실험정보'].iter_rows(max_col=2, values_only=True) if r and r[0]}
        rows = list(wb['raw data'].iter_rows(values_only=True))
        srows = list(wb['요약'].iter_rows(values_only=True)) if '요약' in wb.sheetnames else []
    finally:
        wb.close()
    hi = next((i for i, r in enumerate(rows) if r and r[0] == 'Timestamp'), None)
    if hi is None:
        raise ValueError('raw data에 Timestamp 머리줄 없음')
    H = list(rows[hi])
    ci = H.index('Cycle') if 'Cycle' in H else None
    cyc = {}
    for r in rows[hi + 1:]:
        if r and str(r[0])[:2] == '20':
            c = str(r[ci]) if ci is not None else '#1'
            cyc.setdefault(c, []).append(r)
    sh = list(srows[0]) if srows and srows[0] and srows[0][0] == '구간번호' else SUM_H
    summ = {str(r[0]): dict(zip(sh, r)) for r in srows if r and str(r[0]).startswith('#')}
    return info, H, cyc, summ


def reduce_cycle(H, data):
    ix = {k: H.index(k) for k in RAW if k in H}
    o = {}
    for k, nm in RAW.items():
        col = [r[ix[k]] for r in data] if k in ix else []
        o[nm] = mean(col)
        if nm in ('Q_air', 'dP_air', 'CMM', 'T_ai'):
            o[nm + '_sd'] = sd(col)
    o['N'] = len(data)
    o['시작'], o['끝'] = str(data[0][0])[:19], str(data[-1][0])[:19]
    o['Q_w'] = abs(o['Q_w_raw']) if o['Q_w_raw'] is not None else None
    return o


def derive(o):
    g = lambda k: o.get(k)
    o['dT_air'] = g('T_ao') - g('T_ai') if None not in (g('T_ao'), g('T_ai')) else None
    o['dT_w'] = g('T_wi') - g('T_wo') if None not in (g('T_wi'), g('T_wo')) else None
    o['ITD'] = g('T_wi') - g('T_ai') if None not in (g('T_wi'), g('T_ai')) else None
    if None not in (g('Q_air'), g('Q_w')):
        o['Q_avg'] = (g('Q_air') + g('Q_w')) / 2
        o['EB'] = (g('Q_air') - g('Q_w')) / o['Q_avg'] * 100 if o['Q_avg'] else None   # HXAR 화면 정의
    else:
        o['Q_avg'] = o['EB'] = None
    o['QITD'] = o['Q_avg'] / o['ITD'] if o['Q_avg'] is not None and o['ITD'] else None
    o['m_a'] = g('Vdot') * g('rho_a') if None not in (g('Vdot'), g('rho_a')) else None   # 공기 질량유량 kg/s
    # j · f · Re · 전면풍속 · h_o: Skiving 형상값(A_front · A_min · A_o · L_c)이 hx_geometry.json에 들어오면 추가
    return o


def judge(o, t):
    L = LIMITS
    pc = lambda m, tg, tol: None if m is None or not tg else abs(m - tg) / tg * 100 <= tol + 1e-9
    j = dict(
        공기온도=None if o.get('T_ai') is None or t.get('T') is None else abs(o['T_ai'] - t['T']) <= L['공기온도_K'] + 1e-9,
        풍량=pc(o.get('CMM'), t.get('CMM'), L['풍량_pct']),
        관내유량=pc(o.get('LPM'), t.get('LPM'), L['관내유량_pct']),
        EB=None if o.get('EB') is None else abs(o['EB']) <= L['EB_pct'] + 1e-9,
        출구균일도=None if o.get('uni_post') is None else o['uni_post'] >= L['출구균일도_min'],
    )
    if o.get('반복성') is not None:
        j['반복성'] = o['반복성'] <= L['반복성_pct'] + 1e-9
    v = [x for x in j.values() if x is not None]
    j['전체'] = all(v) if v else None
    return j


def sessions(root):
    """폴더 → 세션 목록. 세션 = (폴더, 실험명). 파일 이름 규칙에 안 맞는 파일은 실험정보로 묶는다."""
    root = Path(root)
    S, fails = {}, []
    for p in sorted(root.rglob('*.xlsx')):
        rel = p.relative_to(root)
        if p.name.startswith('~$') or any(x.startswith('_') for x in rel.parts[:-1]):
            continue
        nm = parse_name(p.name) or {}
        try:
            info, H, cyc, summ = read_book(p)
        except Exception as e:
            fails.append(dict(파일=str(rel), 오류=f'{type(e).__name__}: {e}'))
            continue
        base = nm.get('base') or str(info.get('실험명', p.stem)).split(' (')[0]
        key = (str(rel.parent), base)
        s = S.setdefault(key, dict(폴더=str(rel.parent), 실험명=base, 이름=nm, info=info, 파일=[], cyc={}, 출처={}, 요약={}))
        s['파일'].append(p.name)
        if nm.get('세션파일') or not s['info'].get('완료 구간 수'):
            s['info'] = info if nm.get('세션파일') else s['info']
        for c, rows in cyc.items():
            if c not in s['cyc'] or nm.get('세션파일'):   # 세션파일 우선
                s['cyc'][c], s['출처'][c] = (H, rows), p.name
        for c, v in summ.items():
            s['요약'].setdefault(c, v)
    return S, fails


def target(s, parts):
    d, nm, info = parse_dirs(parts), s['이름'], s['info']
    first = lambda *xs: next((x for x in xs if x is not None), None)
    return dict(T=first(nm.get('T'), d.get('T'), fnum(info.get('입구 공기 온도 (°C)'))),
                CMM=first(nm.get('F'), fnum(info.get('풍속 (CMM)')), d.get('CMM')),
                LPM=first(nm.get('W'), fnum(info.get('물 유량 (LPM)')), d.get('LPM')))


AVG_KEYS = ['T_ai', 'T_ao', 'CMM', 'Vdot', 'rho_a', 'cp_a', 'W_abs', 'RH', 'Patm', 'Q_air', 'Q_w', 'dP_air', 'T_wi', 'T_wo',
            'LPM', 'mdot_w', 'uni_pre', 'uni_post', 'fan', 'Q_air_sd', 'dP_air_sd', 'CMM_sd', 'T_ai_sd']


def reduce_dir(root):
    root = Path(root)
    S, fails = sessions(root)
    out_s, out_c = [], []
    for (folder, base), s in S.items():
        t = target(s, Path(folder).parts)
        cs = []
        for c in sorted(s['cyc'], key=lambda x: int(re.sub(r'\D', '', x) or 0)):
            H, rows = s['cyc'][c]
            o = derive(reduce_cycle(H, rows))
            sm = s['요약'].get(c)
            o['요약대조'] = None if not sm or num(fnum(sm.get('Q_air_avg(W)'))) is None else o['Q_air'] - fnum(sm['Q_air_avg(W)'])
            o.update(사이클=c, 출처=s['출처'][c], 폴더=folder, 실험명=base, 목표=t)
            o['판정'] = judge(o, t)
            cs.append(o)
        if not cs:
            fails.append(dict(파일=f'{folder}\\{base}', 오류='사이클 기록 없음'))
            continue
        out_c += cs
        o = {k: mean([c[k] for c in cs]) for k in AVG_KEYS}
        o = derive(o)
        qa = [c['Q_air'] for c in cs if c['Q_air'] is not None]
        o['반복성'] = (max(qa) - min(qa)) / st.mean(qa) * 100 if len(qa) > 1 else None
        nm = s['이름']
        o.update(폴더=folder, 실험명=base, 목표=t, 구분=nm.get('구분') or s['info'].get('용도'), 날짜=nm.get('날짜'), 큐=nm.get('큐'),
                 사이클수=len(cs), 사이클=', '.join(c['사이클'] for c in cs), 파일=s['파일'], HX=s['info'].get('열교환기 종류'),
                 실험자=s['info'].get('실험자'), 비고=s['info'].get('비고'), 노즐=s['info'].get('노즐 규격'), 버전=s['info'].get('버전'),
                 시작=cs[0]['시작'], 끝=cs[-1]['끝'])
        o['판정'] = judge(o, t)
        out_s.append(o)
    groups = {}
    for o in out_s:
        groups.setdefault((o['목표']['T'], o['목표']['CMM'], o['목표']['LPM']), []).append(o)
    rank = lambda o: (KIND_RANK.get(o['구분'], 0), o['판정']['전체'] is not False, o['날짜'] or '', o['큐'] or 0)
    reps = []
    for k in sorted(groups, key=lambda k: tuple(-1 if x is None else x for x in k)):
        b = max(groups[k], key=rank)
        reps.append(dict(b, 같은조건=len(groups[k]), 후보=[f"{o['구분']} 큐{o['큐']} ({o['사이클수']}사이클)" for o in groups[k] if o is not b]))
    return dict(폴더=str(root), 세션=out_s, 사이클=out_c, 대표=reps, 읽기실패=fails, 허용=LIMITS)


# ── 결과 엑셀 (확인용) ──
COLS = [('목표.T', '목표 공기 °C'), ('목표.CMM', '목표 CMM'), ('목표.LPM', '관내 LPM'), ('구분', '구분'), ('날짜', '날짜'), ('큐', '큐'), ('사이클', '사이클'),
        ('T_ai', 'T_in 공기 °C'), ('T_ao', 'T_out 공기 °C'), ('dT_air', 'ΔT 공기 K'), ('CMM', 'CMM 실측'), ('m_a', 'ṁ 공기 kg/s'),
        ('LPM', 'LPM 실측'), ('T_wi', 'T_in 관내 °C'), ('T_wo', 'T_out 관내 °C'), ('ITD', 'ITD K'),
        ('Q_air', 'Q_air W'), ('Q_w', 'Q_관내 W'), ('Q_avg', 'Q_avg W'), ('EB', 'EB %'), ('QITD', 'Q/ITD W/K'),
        ('dP_air', 'ΔP_air Pa'), ('uni_post', '출구 균일도 %'), ('반복성', '반복성 %'), ('RH', 'RH %'), ('판정', '판정'), ('폴더', '폴더'), ('실험명', '실험명')]
NDEC = {'T_ai': 2, 'T_ao': 2, 'dT_air': 2, 'CMM': 3, 'm_a': 5, 'LPM': 3, 'T_wi': 2, 'T_wo': 2, 'ITD': 2, 'Q_air': 2, 'Q_w': 2, 'Q_avg': 2,
        'EB': 2, 'QITD': 3, 'dP_air': 3, 'uni_post': 2, '반복성': 2, 'RH': 1, '요약대조': 4}


def cell(o, k):
    if k.startswith('목표.'):
        return o['목표'][k[3:]]
    if k == '판정':
        j = o['판정']
        bad = [x for x, v in j.items() if x != '전체' and v is False]
        return '적합' if j['전체'] else ('벗어남: ' + ' · '.join(bad)) if bad else '판정 없음'
    v = o.get(k)
    if isinstance(v, list):
        return ', '.join(map(str, v))
    return round(v, NDEC.get(k, 4)) if isinstance(v, float) else v


def write_xlsx(res, out):
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import get_column_letter
    wb = openpyxl.Workbook()
    ok, bad = PatternFill('solid', fgColor='D9F2E3'), PatternFill('solid', fgColor='FDE9C8')

    def sheet(ws, rows, cols):
        ws.append([c[1] for c in cols])
        for c in ws[1]:
            c.font, c.alignment = Font(bold=True), Alignment(horizontal='center', vertical='center', wrap_text=True)
        jc = [c[0] for c in cols].index('판정') + 1
        for o in rows:
            ws.append([cell(o, k) for k, _ in cols])
            ws.cell(ws.max_row, jc).fill = ok if o['판정']['전체'] else bad
        ws.freeze_panes = 'A2'
        for i, (k, _) in enumerate(cols, 1):
            ws.column_dimensions[get_column_letter(i)].width = {'폴더': 16, '실험명': 34, '판정': 24, '파일': 60, '후보': 30, '출처': 40}.get(k, 10.5)
        ws.row_dimensions[1].height = 32

    sheet(wb.active, res['대표'], COLS + [('같은조건', '같은 조건 세션 수'), ('후보', '나머지 세션')])
    wb.active.title = '대표 (조건별)'
    sheet(wb.create_sheet('세션 전체'), res['세션'], COLS + [('파일', '파일')])
    sheet(wb.create_sheet('사이클 전체'), res['사이클'], [c for c in COLS if c[0] != '반복성'] + [('요약대조', 'Q_air raw−요약 W'), ('출처', '읽은 파일')])
    ws = wb.create_sheet('허용 범위 · 메모')
    ws.append(['항목', '값'])
    for k, v in res['허용'].items():
        ws.append([k, v])
    ws.append([])
    for t in ['값은 raw data를 사이클별로 직접 평균 (요약 시트는 대조: 사이클 시트의 Q_air raw−요약 열)',
              'EB % = (Q_air − Q_관내) / Q_avg × 100 (HXAR 화면 정의). 로거 EnergyBalance(%)는 Q_air / Q_관내 × 100',
              'ITD = 관내 입구 − 공기 입구, Q/ITD = Q_avg / ITD',
              '반복성 = 같은 세션 사이클 간 Q_air (최대 − 최소) / 평균',
              '대표: 같은 조건에서 본실험 > 테스트 > 시운전 → 판정 통과 → 최신',
              'j · f · Re · 전면풍속: Skiving 형상값(A_front · A_min · A_o · L_c)이 hx_geometry.json에 없어 비움']:
        ws.append([t])
    for f in res['읽기실패']:
        ws.append(['읽기 실패', f['파일'], f['오류']])
    ws.column_dimensions['A'].width, ws.column_dimensions['B'].width = 30, 40
    wb.save(out)


# ── 내보내기 (export_data가 부름 → hx_data.js의 airs · air_runs) ──
EXP_KEYS = {'T_ai': 2, 'T_ao': 2, 'dT_air': 2, 'CMM': 3, 'LPM': 3, 'T_wi': 2, 'T_wo': 2, 'ITD': 2, 'Q_air': 2, 'Q_w': 2, 'Q_avg': 2,
            'EB': 2, 'QITD': 3, 'dP_air': 3, 'uni_post': 2, 'RH': 1, '반복성': 2, 'm_a': 6}


def air_files(data_dir):
    """정리된 공기측 파일 (OneDrive 수신 · _ 폴더 제외)."""
    base = Path(data_dir) / AIR_DIR
    if not base.is_dir():
        return []
    out = []
    for p in base.rglob('*.xlsx'):
        rel = p.relative_to(base).parts
        if p.name.startswith('~$') or rel[0] == AIR_INBOX or any(x.startswith('_') for x in rel[:-1]):
            continue
        out.append(p)
    return sorted(out)


def export_air(data_dir, prog_dir, log=print):
    """시료별 세션(대표 표시 포함). 파일 크기 · 수정시각이 그대로면 _진단\\air_cache.json을 다시 쓴다."""
    data_dir, base = Path(data_dir), Path(data_dir) / AIR_DIR
    fs = air_files(data_dir)
    sig = [[str(p.relative_to(base)), p.stat().st_size, int(p.stat().st_mtime)] for p in fs]
    cp = Path(prog_dir) / '_진단' / 'air_cache.json'
    try:
        c = json.loads(cp.read_text(encoding='utf-8'))
        if c.get('sig') != sig or c.get('v') != 1:
            raise ValueError
        runs, fails = c['runs'], c['fails']
    except Exception:
        runs, fails = [], []
        for d in sorted(x for x in base.iterdir() if x.is_dir() and x.name != AIR_INBOX and not x.name.startswith('_')) if base.is_dir() else []:
            r = reduce_dir(d)
            fails += [dict(f, 파일=f'{d.name}\\{f["파일"]}') for f in r['읽기실패']]
            same = {}
            for o in r['세션']:
                same.setdefault((o['목표']['T'], o['목표']['CMM'], o['목표']['LPM']), []).append(o)
            for o in r['세션']:
                t = o['목표']
                x = {k: (round(o[k], dg) if num(o.get(k)) is not None else None) for k, dg in EXP_KEYS.items()}
                x.update(시료=d.name, tT=t['T'], tCMM=t['CMM'], tLPM=t['LPM'], 구분=o['구분'] or '기타', 회차=o['큐'],
                         날짜=(o['시작'] or '')[:10], 시작=o['시작'], 사이클수=o['사이클수'], 실험명=o['실험명'],
                         폴더=f"{d.name}\\{o['폴더']}", 파일=o['파일'], 같은조건=len(same[(t['T'], t['CMM'], t['LPM'])]),
                         판정={k: v for k, v in o['판정'].items()})
                runs.append(x)
            reps = {(o['폴더'], o['실험명']) for o in r['대표']}
            for x, o in zip(runs[len(runs) - len(r['세션']):], r['세션']):
                x['대표'] = (o['폴더'], o['실험명']) in reps
        cp.parent.mkdir(exist_ok=True)
        cp.write_text(json.dumps(dict(v=1, sig=sig, runs=runs, fails=fails), ensure_ascii=False), encoding='utf-8')
        log(f'공기측: 파일 {len(fs)}개 → 세션 {len(runs)}개 (읽기 실패 {len(fails)}개)')
    inbox = base / AIR_INBOX
    meta = dict(대기=sum(1 for p in inbox.rglob('*.xlsx') if not p.name.startswith('~$')) if inbox.is_dir() else 0,
                보류=sum(1 for p in (base / '_보류').rglob('*') if p.is_file()) if (base / '_보류').is_dir() else 0,
                오류=fails[:30], 허용=LIMITS, 출처='OneDrive 냉매-공기_HXAR\\물-공기 실험 데이터 (26 상반기)')
    return meta, runs


if __name__ == '__main__':
    res = reduce_dir(Path(sys.argv[1]))
    if len(sys.argv) > 2:
        write_xlsx(res, sys.argv[2])
    print(json.dumps(dict(세션=len(res['세션']), 사이클=len(res['사이클']), 대표=len(res['대표']), 읽기실패=res['읽기실패']), ensure_ascii=False, indent=1))
