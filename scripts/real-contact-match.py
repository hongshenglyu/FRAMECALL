"""Offline CONTACT for source parts; serial detection, streaming association and scoring."""
import argparse
from contextlib import ExitStack
from fractions import Fraction
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'ai-service'))
from app.contact_candidates import analyze_frames


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def write(path, data):
    with path.open('x', encoding='utf8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def rows(path):
    with path.open(encoding='utf8') as f:
        yield from map(json.loads, f)


def script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def four_methods(config):
    combined = config['methods']['combined']
    config['methods'].update({
        'without-closing-speed': {**combined, 'closing_speed': False},
        'without-relative-velocity-change': {**combined, 'relative_velocity_change': False}
    })
    return config


def score_tracks(tracks, config, emit, methods=None):
    config = four_methods(config)
    if methods:
        config = {**config, 'methods': {name: config['methods'][name] for name in methods}}
    return analyze_frames(tracks, config, emit_event=emit)


def associate_file(path, detected, tracker_config, emit):
    rate = (detected['frames'] - 1) * 1000 / (detected['lastTimeMs'] - detected['firstTimeMs'])
    return script('real-bytetrack').associate(
        rows(path), tracker_config, 1.0, frame_rate=rate, emit_frame=emit
    )[1]


def score_part(directory, segments, output, config, window_config, media_ref, methods=None):
    by_number = {seg['sourceSegmentId']: seg for seg in segments}
    with ExitStack() as stack:
        files = {name: stack.enter_context((output / f'{name}.jsonl').open('x', encoding='utf8'))
                 for name in (methods or four_methods(config)['methods'])}

        def emit(method, event):
            seg = by_number[event['segmentId']]
            tb = Fraction(seg['timeBase'])
            def point(pts):
                return dict(partId=seg['partId'], segmentId=seg['segmentId'], sourcePts=pts)
            start = max(seg['sourceStartPts'], round(Fraction(str(event['startTimeMs'] - window_config['before_ms'])) / (1000 * tb)))
            end = min(seg['sourceEndPts'], round(Fraction(str(event['endTimeMs'] + window_config['after_ms'])) / (1000 * tb)))
            window = dict(id=event['eventId'], kind='SOURCE', mediaRef=media_ref, start=point(start), end=point(end))
            prediction = dict(id=event['eventId'], eventType='CONTACT', peak=point(event['peakSourcePts']),
                              playableClipId=window['id'])
            files[method].write(json.dumps(dict(candidate=event, prediction=prediction, window=window), ensure_ascii=False) + '\n')

        result = score_tracks(rows(directory / 'tracks.jsonl'), config, emit, methods)
    write(output / 'scoring.json', {k: v for k, v in result.items() if k != 'methods'})


def run(args):
    manifest = read(ROOT / 'docs/data/full-match-annotation.json')
    match = next((m for m in manifest['matches'] if m['matchId'] == args.match_id), None)
    if match is None:
        raise ValueError('Unknown matchId in full-match-annotation.json')
    out = args.out.resolve()
    if out.is_relative_to(ROOT / 'storage' / 'annotations'):
        raise ValueError('Use an experiment output directory, not annotation storage')
    out.mkdir(parents=True, exist_ok=args.stage == 'score')
    config = read(ROOT / 'config/contact-candidates.json')
    windows = read(ROOT / 'config/contact-clips.json')
    tracker = yaml.safe_load((ROOT / 'config/bytetrack-p2.yaml').read_text(encoding='utf8'))
    if args.stage == 'full':
        write(out / 'run-config.json', dict(matchId=match['matchId'], detection=dict(imgsz=640, conf=.10),
              tracker=tracker, contact=four_methods(config), reviewWindows=windows))
    else:
        saved = read(out / 'run-config.json')
        if saved['matchId'] != match['matchId'] or not (out / 'complete.json').is_file():
            raise ValueError('Cache is incomplete or belongs to a different match')
        version = Path(tempfile.mkdtemp(prefix='rescore-', dir=out))
        write(version / 'scoring-config.json', dict(contact=four_methods(config), reviewWindows=windows))
    offset = 0.0
    previous_part = None
    previous_continuity = None
    for part in match['parts']:
        directory = out / part['partId']
        if args.stage == 'full':
            import av
            source, identity = script('real-yolo-smoke').manifest_source(SimpleNamespace(
                event_root=args.event_root, part_id=part['partId']))
            if identity['matchId'] != match['matchId'] or source.stat().st_size != part['sizeBytes']:
                raise ValueError(f"Source does not match manifest: {part['partId']}")
            directory.mkdir()
            with av.open(str(source)) as video:
                stream = video.streams.video[0]
                end = Fraction(part['trimEndPts']) * stream.time_base if 'trimEndPts' in part else (
                    Fraction(str(part['endSeconds'])) if part['endSeconds'] is not None
                    else (stream.start_time + stream.duration) * stream.time_base)
            start = Fraction(str(part['startSeconds']))
            detected = script('real-yolo-smoke').run(SimpleNamespace(
                event_root=args.event_root, part_id=part['partId'], imgsz=640, conf=.10, render=False,
                start_seconds=float(start), duration_seconds=float(end-start), source_bounds=(start,end)), directory)
            write(directory/'detection-run.json', detected)
            segments = []
            continuity = previous_continuity if part['continuityId'] == previous_part else part['continuityId']

            def emit(frame):
                nonlocal continuity, offset
                tb = Fraction(frame['sourceTimeBase'])
                n, pts = frame['segmentId'], frame['sourcePts']
                if not segments or n != segments[-1]['sourceSegmentId']:
                    if segments:
                        prior = segments[-1]
                        prior['sourceEndPts'] = prior['lastPts'] + 1
                        offset += float((prior['sourceEndPts']-prior['sourceStartPts'])*Fraction(prior['timeBase'])*1000)
                        offset += float((pts-prior['sourceEndPts'])*tb*1000)
                        continuity = f"{part['partId']}:gap-{n}"
                    segment_id = f"{part['partId']}:S{n}" if n else part['partId']
                    segments.append(dict(partId=part['partId'], segmentId=segment_id,
                                         sourceSegmentId=n, timeBase=str(tb), continuityId=continuity,
                                         sourceStartPts=pts, matchStartMs=offset))
                segments[-1]['lastPts'] = pts
                stream_out.write(json.dumps(frame, ensure_ascii=False)+'\n')

            with (directory/'tracks.jsonl').open('x', encoding='utf8') as stream_out:
                tracking = associate_file(directory/'detections.jsonl', detected, tracker, emit)
            segments[-1]['sourceEndPts'] = max(segments[-1]['lastPts'] + 1, round(end / Fraction(segments[-1]['timeBase'])))
            s = segments[-1]
            offset += float((s['sourceEndPts']-s['sourceStartPts'])*Fraction(s['timeBase'])*1000)
            previous_part, previous_continuity = part['continuityId'], continuity
            write(directory/'tracking-run.json', tracking)
            write(directory/'segments.json', segments)
            destination = directory
        else:
            segments = read(directory/'segments.json')
            destination = version / part['partId']
            destination.mkdir()
        score_part(directory, segments, destination, config, windows, part['relativePath'])
    destination = out if args.stage == 'full' else version
    write(destination / 'complete.json', dict(matchId=match['matchId'], stage=args.stage))
    print(destination)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--match-id', required=True)
    parser.add_argument('--event-root', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--stage', choices=['full', 'score'], default='full')
    args = parser.parse_args()
    if args.stage == 'full' and args.event_root is None:
        parser.error('--event-root is required for full inference')
    run(args)
