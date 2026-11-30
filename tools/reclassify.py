#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""음악 감정 초벌 분류 재계산 도구 (사이트와 같은 규칙 사용)

규칙은 index.html 안의 MOOD-RULES 블록 한 곳에만 있다. 이 스크립트는 그 블록을
quickjs로 실행하므로, 사이트에서 새 파일을 올렸을 때 붙는 분류와 여기서 만드는
분류가 항상 같다. (사전을 고치면 index.html만 고치면 된다.)

쓰임새
1) 기본 기록 다시 만들기 (가은님 데이터)
   python3 tools/reclassify.py --input downloads/sonya-mood-records.json \
       --out-seed data/default-records.js

2) 다른 사람 기록을 친구 기록(JSON)으로 만들기 — 사이트 '데이터' 탭에서 불러오면 됨
   python3 tools/reclassify.py --input ~/Downloads/watch-history.json --kind yt \
       --participant p_friend1 --nickname '참여자 B' --out-json data/peer-friend1.json

3) 통계만 보기
   python3 tools/reclassify.py --input <file> --stats-only

입력으로 받는 것
- 사이트 백업 JSON: {"dataset": {...}, "entries": [...]}
- dataset만 있는 JSON: {"tracks": [...], ...}
- 곡 목록: [{"title","artist","count","hours"(선택)}, ...]
- YouTube Takeout watch-history.json 은 --kind yt 로 넘기면 음악 재생만 추린다.
- 다른 방식으로 모은 시청 기록(예: {"items": [{"title", "artist_or_channel", "watched_date"}]})은
  자동으로 알아보고 곡 단위로 묶는다(시각 정보가 없으면 시간대는 '모름'으로 둔다).
"""
import argparse
import json
import os
import re
import sys
from collections import Counter, OrderedDict
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.dirname(HERE)
import quickjs  # noqa: E402


# ---------------------------------------------------------------- 규칙 로딩
def load_rules(html_path=None):
    html_path = html_path or os.path.join(SITE, 'index.html')
    html = open(html_path, encoding='utf-8').read()
    m = re.search(r'/\* ==== MOOD-RULES:BEGIN ==== \*/(.*?)/\* ==== MOOD-RULES:END ==== \*/', html, re.S)
    if not m:
        sys.exit('index.html 에서 MOOD-RULES 블록을 찾지 못했습니다.')
    return 'var window = {};\n' + m.group(1) + '\n'


class Classifier:
    def __init__(self, html_path=None):
        self.ctx = quickjs.Context()
        self.ctx.eval(load_rules(html_path))

    def classify(self, title, artist, hours, count):
        payload = json.dumps({'title': title or '', 'artist': artist or '', 'hours': hours,
                              'count': count or 1}, ensure_ascii=False)
        self.ctx.set('__t', payload)
        out = self.ctx.eval('var __o=JSON.parse(__t); JSON.stringify(MOOD_RULES.decide('
                            '__o.title, __o.artist, __o.hours, __o.count))')
        return json.loads(out)


# ---------------------------------------------------------------- 입력 읽기
YT_MUSIC_HINT = re.compile(r'(music\.youtube\.com|youtubemusic|YouTube Music)', re.I)


def load_input(path, kind=None):
    """returns (dataset dict, entries list or None)"""
    if path.endswith('.js'):
        s = open(path, encoding='utf-8').read()
        m = re.search(r'=\s*(\{.*\});?\s*$', s, re.S)
        data = json.loads(m.group(1).rstrip().rstrip(';'))
    else:
        data = json.load(open(path, encoding='utf-8'))

    if kind == 'yt' or (isinstance(data, list) and data and isinstance(data[0], dict)
                        and ('header' in data[0] or 'subtitles' in data[0])):
        return dataset_from_watch_history(data), None
    if isinstance(data, dict) and 'dataset' in data:
        return data['dataset'], data.get('entries')
    if isinstance(data, dict) and isinstance(data.get('items'), list):
        return dataset_from_items(data['items']), None
    if isinstance(data, dict) and 'tracks' in data:
        return data, None
    if isinstance(data, list):
        return dataset_from_tracks(data), None
    sys.exit('알 수 없는 입력 형식입니다.')


def norm_hours(h):
    if not isinstance(h, list):
        return None
    try:
        h = [int(x or 0) for x in h]
    except Exception:
        return None
    return (h + [0] * 24)[:24]


def dataset_from_items(items):
    """{items: [{title, artist_or_channel, watched_date, ...}]} → 곡 단위 묶음.

    화면을 훑어 모은 기록에는 재생 시각이 없다. 그래서 hours 는 비워 두고(시간대 '모름'),
    대신 가장 마지막에 들은 날짜와 재생 횟수를 남긴다. 같은 곡을 다시 들은 기록도 횟수로 합친다.
    """
    agg = OrderedDict()
    for it in items:
        title = (it.get('title') or '').strip()
        if not title:
            continue
        artist = (it.get('artist_or_channel') or it.get('channel') or it.get('artist') or '').strip()
        artist = re.sub(r'\s*-\s*Topic$', '', artist).strip()
        date = (it.get('watched_date') or it.get('date') or '')[:10]
        key = (title.lower(), artist.lower())
        rec = agg.setdefault(key, {'title': title, 'artist': artist, 'count': 0,
                                  'hours': None, 'last': None, 'platforms': {'youtube_music': 0}})
        rec['count'] += 1
        rec['platforms']['youtube_music'] += 1
        if date and (not rec['last'] or date > rec['last']):
            rec['last'] = date
    tracks = list(agg.values())
    return {'version': 2, 'source': 'youtube', 'sample': False, 'tracks': tracks,
            'plays': sum(t['count'] for t in tracks), 'uniqueTracks': len(tracks)}


def dataset_from_tracks(items):
    tracks = []
    for it in items:
        tracks.append({
            'title': it.get('title') or it.get('song') or '',
            'artist': it.get('artist') or '',
            'count': int(it.get('count') or it.get('plays') or 1),
            'hours': norm_hours(it.get('hours')),
            'last': it.get('last') or it.get('date'),
            'platforms': it.get('platforms') or {},
        })
    return {'version': 2, 'source': 'list', 'sample': False, 'tracks': tracks,
            'plays': sum(t['count'] for t in tracks), 'uniqueTracks': len(tracks)}


def dataset_from_watch_history(items):
    """YouTube Takeout watch-history.json → 음악 재생만 곡 단위로 묶는다."""
    agg = OrderedDict()
    hours_total = Counter()
    for it in items:
        title = it.get('title') or ''
        if not (title.startswith('Watched ') or it.get('header') == 'YouTube Music'):
            continue
        if not YT_MUSIC_HINT.search(json.dumps(it.get('header', '')) + json.dumps(it.get('subtitles', ''),
                                                                                  ensure_ascii=False)):
            continue
        name = re.sub(r'^(?:Watched|Listened to)\s+', '', title).strip()
        subs = it.get('subtitles') or []
        artist = subs[0].get('name', '') if subs else ''
        artist = re.sub(r'\s*-\s*Topic$', '', artist).strip()
        ts = it.get('time') or ''
        key = (name.lower(), artist.lower())
        rec = agg.setdefault(key, {'title': name, 'artist': artist, 'count': 0,
                                   'hours': [0] * 24, 'last': None, 'platforms': {'youtube_music': 0}})
        rec['count'] += 1
        rec['platforms']['youtube_music'] += 1
        if ts:
            try:
                rec['hours'][int(ts[11:13])] += 1
            except Exception:
                pass
            if not rec['last'] or ts > rec['last']:
                rec['last'] = ts
    tracks = list(agg.values())
    return {'version': 2, 'source': 'youtube_music', 'sample': False, 'tracks': tracks,
            'plays': sum(t['count'] for t in tracks), 'uniqueTracks': len(tracks)}


# ---------------------------------------------------------------- 엔트리 만들기
def track_key(title, artist):
    return (str(title or '').strip().lower(), str(artist or '').strip().lower())


def build_entries(tracks, results, old_entries=None, participant='p_default'):
    old = {}
    for e in old_entries or []:
        old[track_key(e.get('song'), e.get('artist'))] = e
    entries = []
    for i, (t, r) in enumerate(zip(tracks, results)):
        prev = old.get(track_key(t.get('title'), t.get('artist'))) or {}
        hours = t.get('hours')
        has_time = isinstance(hours, list) and any(hours)
        peak = r.get('peakHour') if has_time else None
        if peak is None and has_time:
            peak = max(range(24), key=lambda h: hours[h])
        entry = {
            'id': prev.get('id') or f"auto_{i + 1}",
            'date': prev.get('date') or (str(t.get('last') or '')[:10] or None),
            'slot': prev.get('slot'),
            'song': t.get('title', ''),
            'artist': t.get('artist', ''),
            'platform': prev.get('platform') or (list((t.get('platforms') or {}).keys())[:1] or [''])[0],
            'moods': r['moods'],
            'submoods': r['submoods'],
            'intensity': r['intensity'],
            'confidence': 'low',
            'contexts': r['contexts'],
            'memo': '',
            'plays': int(t.get('count') or 1),
            'peakHour': peak,
            'timeBand': '' if not has_time else (prev.get('timeBand') or
                                                 ('evening' if peak is None else
                                                  'dawn' if peak < 6 else 'morning' if peak < 12
                                                  else 'afternoon' if peak < 18 else 'evening')),
            'auto': True,
            'autoRule': r['rule'],
            'status': 'unconfirmed',
            'participant': prev.get('participant') or participant,
            'createdAt': prev.get('createdAt') or (t.get('last') or None),
            'sample': False,
        }
        if not has_time:
            entry['slot'] = ''       # 재생 시각이 없는 기록은 시간대를 지어내지 않는다
            entry['timeUnknown'] = True
        elif not entry['slot']:
            h = peak if peak is not None else 21
            entry['slot'] = 'dawn' if h < 6 else 'morning' if h < 12 else 'afternoon' if h < 18 else 'evening'
        if not entry['date']:
            entry['date'] = (entry['createdAt'] or '')[:10]
        if entry['createdAt']:
            entry['createdAt'] = entry['createdAt']
        entries.append({k: v for k, v in entry.items() if v is not None})
    return entries


# ---------------------------------------------------------------- 통계·출력
FAMILY_LABEL = {'hot': '화남·강렬', 'up': '신남', 'sad': '슬픔', 'calm': '평온·수면'}
SUB_LABEL = {
    'up_tense': '신남 · 텐션업', 'up_bright': '신남 · 산뜻', 'up_groove': '신남 · 리듬',
    'hot_release': '화남 · 스트레스 해소', 'hot_beat': '화남 · 빡센 비트', 'hot_vent': '화남 · 짜증/분출',
    'sad_breakup': '슬픔 · 이별/그리움', 'sad_dawn': '슬픔 · 새벽 감성', 'sad_lonely': '슬픔 · 우울/위로',
    'calm_sleep': '평온 · 잘 때', 'calm_pray': '평온 · 기도/휴식', 'calm_haze': '평온 · 나른함/몽환',
}


def print_stats(tracks, results):
    total = sum(int(t.get('count') or 1) for t in tracks)
    fam = Counter()
    fam_tr = Counter()
    sub = Counter()
    sub_tr = Counter()
    for t, r in zip(tracks, results):
        c = int(t.get('count') or 1)
        fam[r['family']] += c
        fam_tr[r['family']] += 1
        sub[r['submoods'][0]] += c
        sub_tr[r['submoods'][0]] += 1
    print(f'총 {len(tracks):,}곡 · {total:,}회 재생')
    print(f"{'계열':10}{'재생':>9}{'비율':>8}{'곡수':>8}")
    for f, v in fam.most_common():
        print(f"{FAMILY_LABEL.get(f, f):10}{v:>9,}{v / total * 100:>7.1f}%{fam_tr[f]:>8,}")
    print(f"\n{'세부 감정':22}{'재생':>9}{'비율':>8}{'곡수':>8}")
    for s, v in sub.most_common():
        print(f"{SUB_LABEL.get(s, s):22}{v:>9,}{v / total * 100:>7.1f}%{sub_tr[s]:>8,}")
    unused = [s for s in SUB_LABEL if s not in sub]
    if unused:
        print('라벨 없는 세부 감정:', ', '.join(SUB_LABEL[s] for s in unused))


def dump_seed(path, dataset, entries):
    # 기본 기록을 새로 만들면 버전 아이디도 새로 붙인다 — 방문자 브라우저가 이 값을 보고 최신 분류로 자동 교체한다
    seed_id = datetime.now().strftime('%Y-%m-%d-%H%M')
    dataset = dict(dataset)
    dataset['seed'] = True
    dataset['seedId'] = seed_id
    payload = json.dumps({'seedId': seed_id, 'dataset': dataset, 'entries': entries}, ensure_ascii=False, separators=(',', ':'))
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write('window.__MMJ_SEED__ = ' + payload + ';\n')
    print(f'→ {path}  ({os.path.getsize(path):,} bytes)')


def dump_json(path, dataset, entries, participant, nickname=None):
    who = {'code': participant}
    if nickname:
        who['nickname'] = nickname
    payload = {'participant': who, 'dataset': dataset, 'entries': entries}
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    print(f'→ {path}  ({os.path.getsize(path):,} bytes)')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--input', required=True)
    ap.add_argument('--kind', choices=['yt'], help='YouTube Takeout watch-history.json')
    ap.add_argument('--out-seed', help='window.__MMJ_SEED__ JS 파일 경로')
    ap.add_argument('--out-json', help='친구 기록(백업 JSON) 파일 경로')
    ap.add_argument('--participant', default='p_default')
    ap.add_argument('--nickname', help='친구 기록 파일에 담을 표시 이름 (선택)')
    ap.add_argument('--html', default=None)
    ap.add_argument('--stats-only', action='store_true')
    ap.add_argument('--quiet', action='store_true')
    a = ap.parse_args()

    dataset, old_entries = load_input(a.input, a.kind)
    tracks = dataset.get('tracks') or []
    if not tracks:
        sys.exit('곡 목록이 비어 있습니다.')
    clf = Classifier(a.html)
    results = [clf.classify(t.get('title'), t.get('artist'), t.get('hours'), t.get('count')) for t in tracks]

    if not a.quiet:
        print_stats(tracks, results)
    if a.stats_only:
        return
    entries = build_entries(tracks, results, old_entries, a.participant)
    if a.out_seed:
        dataset = dict(dataset, createdAt=dataset.get('createdAt') or None)
        dump_seed(a.out_seed, dataset, entries)
    if a.out_json:
        dump_json(a.out_json, dataset, entries, a.participant, a.nickname)


if __name__ == '__main__':
    main()
