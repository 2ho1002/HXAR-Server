"""관리자 Face ID 로그인 (WebAuthn 패스키, ES256).

- 등록: 관리자 페이지에 2차 비밀번호로 들어간 뒤 'Face ID 등록' → 아이폰이 이 사이트 전용 키를 만들고 공개키만 서버에 준다.
  web_auth.json['admin']['passkeys']에 공개키(x, y) · 키 id · 서명 횟수만 저장 (비밀키는 아이폰 밖으로 안 나옴).
- 로그인: 서버가 일회용 도전값(2분, 한 번, 그 기기 주소에 묶임)을 주고, 아이폰이 Face ID 확인 뒤 서명 → 서버가 공개키로 확인.
- 확인하는 것: 종류(create/get) · 도전값 · 출처(https://<이 PC의 ts.net 주소>) · 사이트 해시 · 사용자 확인(UV, Face ID) 표시 · 서명.
- HTTPS 주소에서만 된다(아이폰 규칙). 관리자 페이지의 '내 Tailscale 기기만' 확인은 그대로 먼저 거친다.
"""
import base64
import hashlib
import json
import secrets
import struct
import threading
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

import hxar_auth as auth

_CH = {}   # 도전값 → (종류, 마감, 기기 주소)
_L = threading.Lock()


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b'=').decode()


def ub64u(s):
    s = str(s or '')
    return base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))


# ───────── 아주 작은 CBOR 읽기 (WebAuthn에 필요한 만큼) ─────────
def _cbor(b, i=0):
    ib = b[i]
    mt, ai = ib >> 5, ib & 31
    i += 1
    if ai < 24:
        val = ai
    elif ai == 24:
        val = b[i]; i += 1
    elif ai == 25:
        val = struct.unpack('>H', b[i:i + 2])[0]; i += 2
    elif ai == 26:
        val = struct.unpack('>I', b[i:i + 4])[0]; i += 4
    elif ai == 27:
        val = struct.unpack('>Q', b[i:i + 8])[0]; i += 8
    else:
        raise ValueError('지원하지 않는 CBOR')
    if mt == 0:
        return val, i
    if mt == 1:
        return -1 - val, i
    if mt == 2:
        return b[i:i + val], i + val
    if mt == 3:
        return b[i:i + val].decode('utf-8'), i + val
    if mt == 4:
        out = []
        for _ in range(val):
            v, i = _cbor(b, i)
            out.append(v)
        return out, i
    if mt == 5:
        out = {}
        for _ in range(val):
            k, i = _cbor(b, i)
            v, i = _cbor(b, i)
            out[k] = v
        return out, i
    if mt == 7:
        return {20: False, 21: True, 22: None}.get(ai), i
    raise ValueError('지원하지 않는 CBOR')


# ───────── 도전값 ─────────
def challenge(kind, ip):
    c = secrets.token_bytes(32)
    now = time.time()
    with _L:
        for k in [k for k, v in _CH.items() if v[1] < now]:
            _CH.pop(k, None)
        _CH[b64u(c)] = (kind, now + 120, ip)
    return b64u(c)


def _take(c, kind, ip):
    with _L:
        v = _CH.pop(c, None)
    return bool(v) and v[0] == kind and v[1] >= time.time() and v[2] == ip


def _client(cdj_b64, kind, ip, origin):
    cd = json.loads(ub64u(cdj_b64))
    if cd.get('type') != kind:
        raise ValueError('종류가 다름')
    if cd.get('origin') != origin:
        raise ValueError('출처가 다름')
    if not _take(cd.get('challenge', ''), kind, ip):
        raise ValueError('도전값이 없거나 지났음')
    return ub64u(cdj_b64)


def _authdata(ad, rp_id):
    if ad[:32] != hashlib.sha256(rp_id.encode()).digest():
        raise ValueError('사이트가 다름')
    flags = ad[32]
    if not (flags & 0x01 and flags & 0x04):  # UP(사람이 있음) · UV(Face ID 등으로 본인 확인)
        raise ValueError('Face ID 확인이 없음')
    return flags, struct.unpack('>I', ad[33:37])[0]


def passkeys():
    return (auth.load().get('admin') or {}).get('passkeys') or []


# ───────── 등록 ─────────
def reg_options(ip, rp_id):
    ad = auth.load().get('admin') or {}
    return dict(challenge=challenge('webauthn.create', ip), rp=dict(id=rp_id, name='HXAR 관리'),
                user=dict(id=b64u(hashlib.sha256(('hxar-admin:' + ad.get('id', '')).encode()).digest()[:16]),
                          name='HXAR 관리자', displayName='HXAR 관리자'),
                pubKeyCredParams=[dict(type='public-key', alg=-7)], timeout=120000, attestation='none',
                excludeCredentials=[dict(type='public-key', id=k['id']) for k in passkeys()],
                authenticatorSelection=dict(authenticatorAttachment='platform', userVerification='required',
                                            residentKey='preferred'))


def register(body, ip, rp_id, origin, dev):
    _client(body['clientDataJSON'], 'webauthn.create', ip, origin)
    att, _ = _cbor(ub64u(body['attestationObject']))
    ad = att['authData']
    flags, _cnt = _authdata(ad, rp_id)
    if not flags & 0x40:
        raise ValueError('키 정보가 없음')
    n = struct.unpack('>H', ad[53:55])[0]
    cred_id = ad[55:55 + n]
    key, _ = _cbor(ad, 55 + n)
    if key.get(1) != 2 or key.get(3) != -7 or key.get(-1) != 1:
        raise ValueError('지원하지 않는 키 (P-256 ES256만)')
    rec = dict(id=b64u(cred_id), x=b64u(key[-2]), y=b64u(key[-3]), count=_cnt, 기기=dev, 등록=auth._now_s())
    with auth._FILE_LOCK:
        a = auth.load()
        adm = a.setdefault('admin', {})
        adm['passkeys'] = [k for k in adm.get('passkeys', []) if k['id'] != rec['id']] + [rec]
        auth._save(a)
    return len(adm['passkeys'])


def clear():
    with auth._FILE_LOCK:
        a = auth.load()
        if a.get('admin'):
            a['admin']['passkeys'] = []
            auth._save(a)


# ───────── 로그인 ─────────
def login_options(ip, rp_id):
    return dict(challenge=challenge('webauthn.get', ip), rpId=rp_id, timeout=120000, userVerification='required',
                allowCredentials=[dict(type='public-key', id=k['id']) for k in passkeys()])


def verify(body, ip, rp_id, origin):
    cdj = _client(body['clientDataJSON'], 'webauthn.get', ip, origin)
    k = next((x for x in passkeys() if x['id'] == body.get('id')), None)
    if not k:
        raise ValueError('등록되지 않은 키')
    ad = ub64u(body['authenticatorData'])
    _flags, cnt = _authdata(ad, rp_id)
    pub = ec.EllipticCurvePublicNumbers(int.from_bytes(ub64u(k['x']), 'big'), int.from_bytes(ub64u(k['y']), 'big'),
                                        ec.SECP256R1()).public_key()
    try:
        pub.verify(ub64u(body['signature']), ad + hashlib.sha256(cdj).digest(), ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        raise ValueError('서명이 맞지 않음')
    if cnt and k.get('count') and cnt <= k['count']:
        raise ValueError('복제된 키 의심 (서명 횟수)')
    if cnt:
        with auth._FILE_LOCK:
            a = auth.load()
            for x in a['admin'].get('passkeys', []):
                if x['id'] == k['id']:
                    x['count'] = cnt
            auth._save(a)
    return True
