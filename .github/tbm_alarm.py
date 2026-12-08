# PU LINE TBM 알람 — GitHub Actions 예약 실행
# · 마감 점검: 주간 07:30 / 야간 16:20 (KST) 에 그날 해당 근무조 TBM 기록이 없으면 알림 (반장 + 관리자)
# · 문제 알림: 15분마다 '확인 필요' TBM 저장 건(pushSent=false)을 관리자에게 보내고 pushSent=true 로 표시
# 알림 경로: TBM 앱 웹 푸시 (관리 탭 「알림 받기」로 등록한 기기) + ntfy (예전 방식, 구독자 있을 때만 의미)
import json, os, sys, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone

PROJECT = 'cams-torque'
API_KEY = 'AIzaSyDZZSI3ib_rmGz4gSMe0DgZs650IuTCvKs'   # Firebase 웹 공개 키 (앱 소스와 동일)
BASE = f'https://firestore.googleapis.com/v1/projects/{PROJECT}/databases/(default)/documents'
TOPIC_ADMIN, TOPIC_LEADER = 'cams-tbm-admin-ca1e3d999e', 'cams-tbm-leader-ca1e3d999e'
DEADLINE = {'주간': '07:30', '야간': '16:20'}
DEADLINE_CRONS = {'30 22 * * *', '20 7 * * *'}
APP_URL = 'https://ghksrl10-cpu.github.io/cams-portal/TBM/'
KST = timezone(timedelta(hours=9))


# ---------- Firestore REST ----------
def http(url, data=None, method='GET'):
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None, method=method,
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def get_doc(path):
    try:
        return http(f'{BASE}/{path}?key={API_KEY}').get('fields', {})
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def val(v):
    if v is None: return None
    if 'mapValue' in v: return {k: val(x) for k, x in v['mapValue'].get('fields', {}).items()}
    if 'arrayValue' in v: return [val(x) for x in v['arrayValue'].get('values', [])]
    for k in ('stringValue', 'booleanValue', 'timestampValue', 'doubleValue'):
        if k in v: return v[k]
    if 'integerValue' in v: return int(v['integerValue'])
    return None


def patch_fields(path, fields, mask):
    q = '&'.join(f'updateMask.fieldPaths={m}' for m in mask)
    http(f'{BASE}/{path}?{q}&key={API_KEY}', {'fields': fields}, 'PATCH')


def pending_alerts():
    q = {'structuredQuery': {'from': [{'collectionId': 'tbm'}],
                             'where': {'fieldFilter': {'field': {'fieldPath': 'pushSent'}, 'op': 'EQUAL', 'value': {'booleanValue': False}}}}}
    out = []
    for row in http(f'{BASE}:runQuery?key={API_KEY}', q, 'POST'):
        d = row.get('document')
        if d: out.append((d['name'].split('/documents/')[1], {k: val(v) for k, v in d.get('fields', {}).items()}))
    return out


# ---------- 보내기 ----------
def ntfy(topic, title, msg, prio=4):
    body = json.dumps({'topic': topic, 'title': title, 'message': msg, 'priority': prio, 'tags': ['warning']}).encode()
    urllib.request.urlopen(urllib.request.Request('https://ntfy.sh/', data=body, method='POST', headers={'Content-Type': 'application/json'}), timeout=20).read()


def push_subs(settings):
    return {k: v for k, v in (val(settings.get('push')) or {}).items() if v and v.get('sub')}


def web_push(subs, roles, title, body, urgent=False):
    key = os.environ.get('VAPID_PRIVATE', '').strip()
    if not key:
        print('VAPID_PRIVATE 비밀값 없음 — 앱 알림 건너뜀'); return
    from pywebpush import webpush, WebPushException
    payload = json.dumps({'title': title, 'body': body, 'urgent': urgent, 'url': APP_URL, 'tag': title[:20]}, ensure_ascii=False)
    for sid, s in subs.items():
        if s.get('role') not in roles: continue
        try:
            webpush(subscription_info=s['sub'], data=payload, vapid_private_key=key, vapid_claims={'sub': APP_URL}, ttl=3600)
            print('push ok:', s.get('name'), s.get('role'))
        except WebPushException as e:
            code = getattr(e.response, 'status_code', None)
            print('push 실패:', s.get('name'), code)
            if code in (404, 410):   # 앱 지움 · 알림 끔 → 목록에서 삭제
                try: patch_fields('settings/tbm', {}, [f'push.{sid}']); print('  만료 기기 삭제', sid)
                except Exception as x: print('  삭제 실패', x)


def send(subs, roles, title, body, urgent=False, prio=4):
    web_push(subs, roles, title, body, urgent)
    for t in ([TOPIC_ADMIN] if roles == ('admin',) else [TOPIC_ADMIN, TOPIC_LEADER]):
        try: ntfy(t, title, body, prio)
        except Exception as e: print('ntfy 실패', e)
    print('sent:', title, '|', body)


# ---------- 점검 ----------
def check_deadline(st, subs, now):
    shift = '주간' if now.hour < 12 else '야간'      # 실행 지연이 있어도 오전 실행 = 주간 점검
    date = now.strftime('%Y-%m-%d')
    if not (val(st.get('alarmOn')) or False):
        print('미기록 알람 꺼짐 (관리 탭에서 켜야 동작)'); return
    hol, ext = val(st.get('holidays')) or [], val(st.get('extraDays')) or []
    if not (date in ext or (date not in hol and now.weekday() < 5)):
        print(date, '휴무일 — 점검 안 함'); return
    found = False
    for crew in ('A', 'B'):
        f = get_doc(f'tbm/{crew}__{date}')
        if f is not None and (val(f.get('shift')) or '주간') == shift:
            found = True
    print(date, shift, '기록 있음' if found else '미기록')
    if not found:
        send(subs, ('leader', 'admin'), f'{shift} TBM 미기록',
             f'{now:%m/%d} {shift} TBM 기록이 {DEADLINE[shift]}까지 없습니다. TBM 후 바로 기록해 주세요.', urgent=True, prio=5)


def check_alerts(subs, now):
    for path, f in pending_alerts():
        m = f.get('pushMsg') or {}
        upd = f.get('updatedAt')
        fresh = True
        if upd:
            try: fresh = now - datetime.fromisoformat(upd.replace('Z', '+00:00')) < timedelta(hours=3)
            except ValueError: pass
        if fresh and m.get('title'):
            web_push(subs, ('admin',), m['title'], m.get('body', ''))
        print('문제 알림', '보냄' if fresh else '오래돼 건너뜀', path)
        patch_fields(path, {'pushSent': {'booleanValue': True}}, ['pushSent'])


def main():
    now = datetime.now(KST)
    st = get_doc('settings/tbm') or {}
    subs = push_subs(st)
    print('알림 기기', len(subs), '대')
    if os.environ.get('TBM_TEST') == '1':
        send(subs, ('leader', 'admin'), 'TBM 알람 시험', f'{now:%m/%d %H:%M} 예약 알람 경로 정상', prio=3)
        return
    if os.environ.get('SCHED', '') in DEADLINE_CRONS:
        check_deadline(st, subs, now)       # 마감 점검 실행 (같은 시각 15분 실행이 문제 알림 담당)
    else:
        check_alerts(subs, now)


if __name__ == '__main__':
    try:
        main()
    except Exception as e:
        print('오류:', e); sys.exit(1)
