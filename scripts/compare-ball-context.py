"""Replay fixed A windows over sampled source intervals with a football-only sidecar."""
import argparse
import json
import math
from bisect import bisect_left, bisect_right
from collections import Counter
from fractions import Fraction
from pathlib import Path
from runpy import run_path
from statistics import median

shared = run_path(str(Path(__file__).with_name('summarize-contact-development.py')))
rows, read, union, runs = (shared[k] for k in ('rows', 'read', 'union', 'RUNS'))


def point(track):
    return ((track['x1'] + track['x2']) / 2, track['y2'])


def height(track):
    return max(1, track['y2'] - track['y1'])


def ball_observation(frame, hits, previous, dt):
    # A single plausible ground-level ball near a visible participant.
    tracks = frame['people']
    if not previous or not 0 < dt <= .15 or len(hits) != 1 or hits[0]['confidence'] < .25:
        return None
    shared_keys = tracks.keys() & previous.keys()
    if len(shared_keys) < 3:
        return None
    dx, dy = [median(point(tracks[k])[j] - point(previous[k])[j] for k in shared_keys) for j in (0, 1)]
    if math.hypot(dx, dy) > .18 * median(height(tracks[k]) for k in shared_keys):
        return None
    hit = hits[0]
    x, y = hit['center']
    a,b,c,d = hit['bbox']
    if not .55 <= (c-a)/max(1,d-b) <= 1.8:
        return None
    anchors = [t for t in tracks.values() if abs(y-t['y2']) <= .45*height(t)
               and .04 <= (d-b)/height(t) <= .40 and math.dist((x,y),point(t)) <= 1.4*height(t)]
    if not anchors:
        return None
    return dict(xy=(x,y), scale=median(height(t) for t in anchors), camera=(dx,dy))


def context(frames, balls):
    last = None
    streak = []
    for f,b in zip(frames,balls,strict=True):
        assert all(f[k]==b[k] for k in ('matchId','partId','frameIndex','segmentId','sourceTimeBase','sourcePts'))
        f['people'] = {t['trackKey']:t for t in f.pop('tracks')}
        dt = (f['timeMs']-last['timeMs'])/1000 if last else 0
        adjacent = last and f['segmentId']==last['segmentId'] and f['frameIndex']==last['frameIndex']+1
        obs = ball_observation(f,b['football'],last['people'] if adjacent else {},dt)
        f['ball'] = None
        if obs:
            if streak:
                prior = streak[-1][1]
                predicted = [v+shift for v,shift in zip(prior['xy'],obs['camera'])]
                if math.dist(predicted,obs['xy']) > (.20 + 8*dt)*obs['scale']:
                    streak = []
            obs['run'] = streak[0][0]['frameIndex'] if streak else f['frameIndex']
            streak.append((f,obs))
            if len(streak)>=3 and f['timeMs']-streak[0][0]['timeMs']>=100:
                # Offline evidence requires three consistent frames spanning at least 100 ms.
                for frame,value in reversed(streak):
                    if frame['ball'] is not None:
                        break
                    frame['ball'] = value
        else:
            streak = []
        last = f


def classify(ep, frames, times, seg):
    keys = ep['pairTrackKeys']
    optimistic = False
    far_all = True
    evidence = []
    near_evidence = []
    for span in ep['evidenceIntervals']:
        lo,hi = span['startTimeMs']-350, span['endTimeMs']+350
        section = frames[bisect_left(times,lo):bisect_right(times,hi)]
        far = []
        runs_seen = set()
        near = []
        for f in section:
            obs = f['ball'] if f['segmentId']==seg else None
            if obs:
                optimistic = True
            if not obs or not all(k in f['people'] for k in keys):
                near = []
                continue
            pair = [f['people'][k] for k in keys]
            dist = [math.dist(point(t),obs['xy'])/height(t) for t in pair]
            if min(dist)>=3:
                far.append(f['timeMs'])
                runs_seen.add(obs['run'])
            # Simultaneous off-ball or ambiguous observations invalidate a continuous near run.
            if max(dist)>1.4 or math.dist(*map(point,pair)) < .12*min(map(height,pair)):
                near = []
                continue
            if near and (obs['run']!=near[-1][0]['ball']['run'] or f['frameIndex']!=near[-1][0]['frameIndex']+1 or
                         f['timeMs']-near[-1][0]['timeMs']>150):
                near = []
            near.append((f,dist))
            first,initial = near[0]
            if len(near)>=3 and f['timeMs']-first['timeMs']>=100:
                # Each participant closes on the ball or moves in its direction after camera correction.
                shift = [sum(item['ball']['camera'][j] for item,_ in near[1:]) for j in (0,1)]
                move = [obs['xy'][j]-first['ball']['xy'][j]-shift[j] for j in (0,1)]
                motion = []
                for i,t in enumerate(pair):
                    step = [point(t)[j]-point(first['people'][keys[i]])[j]-shift[j] for j in (0,1)]
                    along = sum(u*v for u,v in zip(step,move))/max(1,math.hypot(*move))
                    motion.append(initial[i]-dist[i]>=.12 or along>=.12*height(t))
                if all(motion):
                    near_evidence = [first['sourcePts'],f['sourcePts']]
        # No deferral through a contradictory observation, long gap or truncated context.
        fully_far = (len(runs_seen)==1 and len(far)>=3 and far[0]<=lo+100 and far[-1]>=hi-100
                     and max(b-a for a,b in zip(far,far[1:]))<=150)
        for f in section:
            if f['ball'] and f['segmentId']==seg and all(k in f['people'] for k in keys):
                if f['timeMs'] not in far:
                    fully_far = False
                    break
        far_all &= fully_far
        if fully_far:
            evidence.append([far[0],far[-1]])
    if near_evidence:
        return 'RELATED',optimistic,dict(nearSourcePts=near_evidence)
    if far_all and evidence:
        return 'UNRELATED',optimistic,dict(farRangesMs=evidence)
    return 'UNKNOWN',optimistic,{}


def compare(sample, directory):
    part = sample['partId']
    mid = part.rsplit('-',1)[0]
    cache = Path('storage/experiments')/runs[mid]/part
    lo,hi = sample['start'],sample['end']
    balls = list(rows(directory/(sample['sample']+'.jsonl')))
    frames = []
    for f in rows(cache/'tracks.jsonl'):
        if f['timeMs']>=hi*1000:
            break
        if f['timeMs']>=lo*1000:
            frames.append(f)
    context(frames,balls)
    times = [f['timeMs'] for f in frames]
    peaks = {f['frameIndex']:f for f in frames}
    windows = dict(A=[],main=[],deferred=[],all=[],optimisticMain=[])
    details = []
    counts = Counter()
    for record in rows(cache/'combined.jsonl'):
        c,w = record['candidate'],record['window']
        tb = Fraction(c['sourceTimeBase'])
        a,b = [float(w[k]['sourcePts']*tb) for k in ('start','end')]
        a,b = max(a,lo),min(b,hi)
        if a>=b:
            continue
        f = peaks.get(c['peakFrameIndex'])
        if f:
            assert c['peakSourcePts']==f['sourcePts'] and c['segmentId']==f['segmentId']
            assert set(c['peakEvidence']['pairTrackKeys'])<=f['people'].keys()
        pairs = []
        for ep in c['pairEpisodes']:
            state,possible,why = classify(ep,frames,times,c['segmentId'])
            counts[state]+=1
            pairs.append(dict(keys=ep['pairTrackKeys'],state=state,hasBallContext=possible,**why))
        assert pairs
        queue = 'deferred' if all(e['state']=='UNRELATED' for e in pairs) else 'main'
        for key in ('A',queue,'all'):
            windows[key].append((a,b))
        if not all(e['hasBallContext'] for e in pairs):
            windows['optimisticMain'].append((a,b))
        details.append(dict(id=c['eventId'],peak=c['peakSourcePts'],score=c['candidateScore'],window=w,
                            pairs=pairs,queue=queue,priority=any(e['state']=='RELATED' for e in pairs)))
    duration = {k:round(sum(b-a for a,b in union(v)),6) for k,v in windows.items()}
    assert union(windows['main']+windows['deferred'])==union(windows['A'])
    return dict(part=part,start=lo,end=hi,pairs=counts,windows={k:len(v) for k,v in windows.items()},
                seconds=duration,trustedFrames=sum(f['ball'] is not None for f in frames),frames=len(frames),
                entries=details)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sidecar',type=Path)
    args=parser.parse_args()
    with (args.sidecar/'context.jsonl').open('x',encoding='utf8') as out:
        for sample in read(args.sidecar/'summary.json')['samples']:
            result=compare(sample,args.sidecar)
            print(json.dumps(result),file=out)
            print({k:v for k,v in result.items() if k!='entries'},flush=True)
