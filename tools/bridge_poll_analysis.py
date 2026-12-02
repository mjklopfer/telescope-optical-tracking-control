"""Summarize AUX traffic before loss of encoder replies from a Bridge events.jsonl."""
import argparse
from collections import Counter
import json
from pathlib import Path
import statistics


def analyze(rows, interval=30):
    axes = (16, 17)
    packets = []
    for row in rows:
        if row.get('event') != 'bridge_packet':
            continue
        frame = bytes.fromhex(row['hex'])
        if len(frame) < 6:
            continue
        outbound = row['direction'] in ('local', 'client')
        axis = frame[3] if outbound else frame[2]
        if axis not in axes:
            continue  # Adapter echo of an outgoing packet.
        packets.append((row['monotonic'], outbound, axis, frame[4], frame[5:-1]))
    last = max(t for t, out, _, cmd, data in packets if not out and cmd == 1 and len(data) == 3)
    result = {}
    for label, lo, hi in [('earlier', last-5*interval, last-4*interval),
                          ('preceding', last-2*interval, last-interval),
                          ('last_replies', last-interval, last),
                          ('after_last_reply', last, last+interval)]:
        summary = {}
        for axis, name in zip(axes, ('azimuth', 'elevation')):
            counts = Counter()
            pending = []
            delays = []
            ambiguous = False
            last_target = None
            for stamp, out, motor, cmd, data in packets:
                if not lo < stamp <= hi or motor != axis:
                    continue
                if out and cmd == 1 and not data:
                    counts['reads'] += 1
                    pending.append(stamp)
                    ambiguous |= len(pending) > 1
                    counts['peak_unmatched_reads'] = max(counts['peak_unmatched_reads'], len(pending))
                elif not out and cmd == 1 and len(data) == 3:
                    counts['replies'] += 1
                    if pending:
                        sent = pending.pop(0)
                        if not ambiguous:
                            delays.append((stamp-sent)*1000)
                        if not pending:
                            ambiguous = False
                elif out and cmd in (2, 23):
                    counts['gotos'] += 1
                    if last_target == (cmd, data):
                        counts['identical_successive_gotos'] += 1
                    last_target = (cmd, data)
                elif out and cmd in (36, 37) and data == bytes([0]):
                    counts['stops'] += 1
                    last_target = None
            summary[name] = dict(counts, unmatched_at_end=len(pending),
                                 isolated_reply_median_ms=round(statistics.median(delays), 1) if delays else None,
                                 isolated_reply_samples=len(delays))
        result[label] = summary
    return dict(interval_seconds=interval, last_position_reply_monotonic=last,
                seconds_logged_after_last_position_reply=round(packets[-1][0]-last, 2),
                windows=result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('events', type=Path)
    args = parser.parse_args()
    with args.events.open(encoding='utf8') as stream:
        print(json.dumps(analyze(map(json.loads, stream)), indent=2))
