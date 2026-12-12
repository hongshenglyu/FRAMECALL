"""Upload adapter for the verified P1/P2 scripts and P3/P4 modules. No mock fallback."""
from pathlib import Path
from types import SimpleNamespace
from fractions import Fraction
from collections import defaultdict
import importlib.util
import json
import os
import sys
import threading
import time

from .schemas import AnalysisResult, DisputeEventResult, ProgressUpdate
from .security import send_progress
from .contact_clips import plan_windows

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'scripts'))
GPU = threading.Lock()


class AnalysisCancelled(Exception):
    pass


def script(name):
    spec = importlib.util.spec_from_file_location(name.replace('-', '_'), ROOT/'scripts'/f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_real_contact(request, cancel_checker):
    def check():
        if cancel_checker(request.task_id):
            raise AnalysisCancelled()
    while not GPU.acquire(timeout=0.2):
        check()
    try:
        check()
        return execute(request, check)
    finally:
        GPU.release()


def plan_review_windows(events, tracks, config):
    by_segment = {}
    for event in events:
        by_segment.setdefault(event['segmentId'], []).append(event)
    bounds = {}
    for frame in tracks:
        segment = frame['segmentId']
        start, _ = bounds.get(segment, (frame['timeMs'], None))
        bounds[segment] = start, frame['timeMs']
    windows = []
    for segment, candidates in by_segment.items():
        planned = plan_windows(candidates, *bounds[segment], **config)
        if len(by_segment) > 1:
            for window in planned:
                window['clipId'] = f"segment-{segment}-{window['clipId']}"
        windows.extend(planned)
    return windows


def restrict_candidates(originals, processes, unknown, excluded):
    """Apply confirmed non-playing intervals [start, end) to the upload only."""
    def clip(pts, window):
        lo, hi = window
        for start, end in excluded:
            if start <= pts < end:
                return None
            if pts < start:
                hi = min(hi, start)
            else:
                lo = max(lo, end)
        return (lo, hi) if lo <= pts < hi else None

    for key, item in list(originals.items()):
        window = clip(item['event']['peakSourcePts'], item['window'])
        if window:
            item['window'] = window
        else:
            del originals[key]
    retained = []
    for process in processes:
        window = clip(process['seed']['pts'], process['window'])
        if (window and all(key in originals for key in process['candidateIds'])
                and all(window[0] <= hit['pts'] < window[1] for hit in process['accepted'])):
            process['window'] = window
            retained.append(process)
    return retained, [key for key in unknown if key in originals]


def execute(request, check):
    import yaml
    from .match_periods import MatchPeriods
    out = Path(request.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    stages = []
    def progress(stage, percent):
        check()
        stages.append(dict(stage=stage, elapsedSeconds=time.perf_counter()-started))
        send_progress(request, ProgressUpdate(taskId=request.task_id, stage=stage, progressPercent=percent, message=stage))
    def write(name, value):
        (out/name).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf8')
    progress('EXTRACTING', 8)
    def read(path):
        return json.loads(path.read_text(encoding='utf8'))
    plan = read(ROOT/'scripts/v34-01.json')
    name, size, half = plan['models']['D2']
    weights = Path(os.getenv('FRAMECALL_D2_WEIGHTS', str(ROOT/'storage/experiments/v34-01/weights/yolov8l.pt')))
    if not weights.is_file():
        raise RuntimeError('D2_WEIGHTS_MISSING')
    predict = dict(plan['predict'], imgsz=size, half=half)
    progress('DETECTING', 15)
    periods = MatchPeriods()
    detection = script('real-yolo-smoke').run(SimpleNamespace(video_path=request.video_path, task_id=request.task_id,
        observe_frame=periods.observe,
        start_seconds=0, duration_seconds=None, imgsz=size, conf=predict['conf'], render=False, predict=predict,
        weights_meta=dict(localPath=str(weights.resolve()), sha256=plan['weightsSha256'][name]), check_cancel=check), out)
    write('detection-run.json', detection)
    progress('TRACKING', 50)
    config = yaml.safe_load((ROOT/'config/bytetrack-p2.yaml').read_text(encoding='utf8'))
    pipeline = script('real-contact-match')
    path = out/'tracks.jsonl'
    bounds = {}
    def retain(row):
        check()
        pts = row['sourcePts']
        segment = bounds.setdefault(row['segmentId'], [pts, pts, pts, row['sourceTimeBase']])
        segment[1], segment[2] = segment[2], pts
        file.write(json.dumps(row, ensure_ascii=False)+'\n')
    with path.open('w', encoding='utf8') as file:
        tracking = pipeline.associate_file(out/'detections.jsonl', detection, config, retain)
    write('tracking-run.json', tracking)
    progress('EVENT_ANALYSIS', 68)
    window = read(ROOT/'config/contact-clips.json')
    originals = {}
    def keep(_method, event):
        first, previous, last, time_base = bounds[event['segmentId']]
        tb = Fraction(time_base)
        step = round(Fraction(str(detection['lastDurationMs'])) / (1000*tb)) if event['segmentId']==max(bounds) else last-previous
        to_pts = lambda ms: round(Fraction(str(ms)) / (1000*tb))
        originals[event['eventId']] = dict(event=event, window=(
            max(first, to_pts(event['startTimeMs']-window['before_ms'])),
            min(last+max(1, step), to_pts(event['endTimeMs']+window['after_ms']))))
    def frames():
        for row in pipeline.rows(path):
            check()
            yield row
    candidates = pipeline.score_tracks(frames(), read(ROOT/'config/contact-candidates.json'), keep, ['combined'])
    first, last = detection['firstTimeMs'], detection['lastTimeMs']
    source = dict(matchId=None, partId=None, localScopeId=f'UPLOAD-T{request.task_id}', identityStatus='UNCONFIRMED_UPLOAD',
                  relativePath=Path(request.video_path).name, timeline='UPLOADED_FILE_PTS',
                  sampleStartTimeMs=first, sampleEndTimeMs=last, mediaOriginMs=detection['mediaOriginMs'])
    progress('CLIPPING', 82)  # Produce exact source windows instead of repeatedly encoding the upload.
    select = script('v34-07')
    processes, unknown = select.select_v1(path, originals, read(ROOT/'config/contact-visibility.07.dev.json')['V1'], check)
    excluded = periods.exclusions()
    if excluded:
        processes, unknown = restrict_candidates(originals, processes, unknown, excluded)
    write('candidates.json', dict(A=originals, V1=processes, unknown=unknown, statistics=candidates['statistics']))
    groups = defaultdict(list)
    for process in processes:
        groups[process['seed']['uid'][0]].append(process)
    results = []
    for key, item in sorted(originals.items(), key=lambda kv: kv[1]['event']['peakTimeMs']):
        event = item['event']
        peak = event['peakEvidence']
        metrics = [dict(name='min_distance', value=event['minNormalizedDistance'], unit='框高', description='最小归一化距离')]
        for name, field, reason in [('closing_speed','closingSpeedHeightPerSecond','closingUnavailableReason'),
                                    ('relative_velocity_delta','relativeVelocityChangeHeightPerSecond','velocityChangeUnavailableReason')]:
            metrics.append(dict(name=name, value=peak[field], unit='框高/秒', description='局部图像平面运动证据', unavailableReason=peak[reason]))
        tb = Fraction(event['sourceTimeBase'])
        lo, hi = item['window']
        media = dict(kind='SOURCE', startPts=lo, endPts=hi, timeBase=str(tb), segmentId=event['segmentId'],
                     startMs=float(lo*tb*1000), endMs=float(hi*tb*1000))
        metadata = dict(source=source, candidate=event, reviewWindow=media, v1Processes=groups[key])
        results.append(DisputeEventResult(externalId=event['eventId'], eventType='CONTACT', riskLevel='UNCERTAIN',
            timestampMs=round(event['peakTimeMs']), windowStartMs=round(media['startMs']), windowEndMs=round(media['endMs']),
            involvedTrackIds=[int(p['trackKey'].rsplit(':T',1)[1]) for p in event['trackParticipants']],
            summary='真实接触候选，需人工复核；非犯规概率或自动判罚', evidenceMetrics=metrics, trackBoxes=[],
            keyframePath='', clipPath='',
            confidence=event['candidateScore'], contactMetadata=metadata))
    check()
    metrics = dict(mode='REAL_CONTACT', mockFallback=False, source=source, detection=detection,
                   excludedSourcePts=excluded,
                   tracking=tracking, candidateStatistics=candidates['statistics'], originalCandidates=len(results),
                   v1Processes=len(processes), clips=0, boundCandidates=len(results),
                   elapsedSeconds=time.perf_counter()-started, stages=stages)
    result = AnalysisResult(taskId=request.task_id, status='SUCCEEDED', stage='COMPLETED', progressPercent=100,
        resultJsonPath=str(out/'analysis_result.json'), events=results, metrics=metrics)
    (out/'analysis_result.json').write_text(result.model_dump_json(by_alias=True, indent=2), encoding='utf8')
    progress('COMPLETED', 100)
    return result
