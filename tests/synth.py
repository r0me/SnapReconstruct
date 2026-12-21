"""Build synthetic Snapchat-style exports with ffmpeg.

Every "video" is a generated pattern whose overall brightness ramps over time,
so the last frame of one segment closely matches the first frame of the next
while frames a whole segment apart (or from a different pattern) are far
apart. Segments are cut from one continuous render, just like Snapchat's
~10s splits, but kept short (2s at 15fps, 180x320) so the suite runs fast.
"""
import json
import os
import shutil
import subprocess

SIZE = '180x320'
RATE = 15
SEG_S = 2

# Distinct luminance patterns; each rises steadily with T so non-adjacent
# segments of the same video never look alike.
RAMP_A = "clip(20+30*T+20*sin(X/9+Y/23+3*T),0,255)"
RAMP_B = "clip(30+28*T+25*sin(Y/7-X/31+2*T),0,255)"

# Unrelated single clips (mean gray distance to the ramps is > 50).
TESTSRC = f'testsrc2=size={SIZE}:rate={RATE}'
BARS = f'smptehdbars=size={SIZE}:rate={RATE}'

CODECS = {'h264': 'libx264', 'hevc': 'libx265'}


def have_ffmpeg():
    return bool(shutil.which('ffmpeg') and shutil.which('ffprobe'))


def ramp_source(expr, total_s):
    return (f'color=c=black:size={SIZE}:rate={RATE}:duration={total_s},'
            f"format=gray,geq=lum='{expr}'")


def encode(out_path, source, start, duration, creation_time, codec='h264',
           audio=True):
    """Cut [start, start+duration) out of a lavfi source and encode it."""
    cmd = ['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i', source]
    if audio:
        cmd += ['-f', 'lavfi', '-i',
                f'sine=frequency=440:duration={start + duration + 1}']
    cmd += ['-ss', str(start), '-t', str(duration), '-map', '0:v']
    if audio:
        cmd += ['-map', '1:a', '-c:a', 'aac', '-b:a', '64k']
    cmd += ['-c:v', CODECS[codec], '-pix_fmt', 'yuv420p']
    if codec == 'hevc':
        cmd += ['-x265-params', 'log-level=error', '-tag:v', 'hvc1']
    cmd += ['-metadata', f'creation_time={creation_time}', out_path]
    subprocess.run(cmd, check=True, capture_output=True)


def make_split_video(media_dir, names, expr, creation_time, codecs=None,
                     audios=None):
    """Write one continuous video as len(names) consecutive segments.

    names[i] is the file name of segment i (in true playback order); pass
    names whose alphabetical order differs from playback order to prove the
    tool orders by frame content and not by name."""
    codecs = codecs or ['h264'] * len(names)
    audios = audios or [True] * len(names)
    src = ramp_source(expr, SEG_S * len(names) + 1)
    for i, (name, codec, audio) in enumerate(zip(names, codecs, audios)):
        encode(os.path.join(media_dir, name), src, i * SEG_S, SEG_S,
               creation_time, codec, audio)


def make_single(media_dir, name, source, creation_time, codec='h264'):
    encode(os.path.join(media_dir, name), source, 0, SEG_S, creation_time, codec)


def write_history(export_dir, events):
    """events: list of (epoch_seconds, sender). Snapchat's
    'Created(microseconds)' field actually holds epoch milliseconds."""
    json_dir = os.path.join(export_dir, 'json')
    os.makedirs(json_dir, exist_ok=True)
    msgs = [{'From': who, 'Media Type': 'VIDEO',
             'Created(microseconds)': int(ts * 1000)} for ts, who in events]
    with open(os.path.join(json_dir, 'snap_history.json'), 'w') as fh:
        json.dump({'friend': msgs}, fh)
