"""Lays a music track under a rendered demo video: starts with the picture, fades in, fades out
with the end card. The track itself is not kept in the repository (its licence allows use in a
video, not passing the file on).
    add_music.py <video.mp4> <music.mp3> <out.mp4> [start offset in the track, seconds]"""
import json
import subprocess
import sys

import imageio_ffmpeg

video, track, out = sys.argv[1:4]
offset = float(sys.argv[4]) if len(sys.argv) > 4 else 0.0
ff = imageio_ffmpeg.get_ffmpeg_exe()
probe = subprocess.run([ff, "-i", video], capture_output=True, text=True).stderr
dur = next(float(h) * 3600 + float(m) * 60 + float(s)
           for line in probe.splitlines() if "Duration:" in line
           for h, m, s in [line.split("Duration:")[1].split(",")[0].strip().split(":")])
fade_out = 3.5
af = (f"atrim={offset}:{offset + dur},asetpts=PTS-STARTPTS,"
      f"afade=t=in:st=0:d=1.2,afade=t=out:st={dur - fade_out}:d={fade_out},volume=0.85")
subprocess.run([ff, "-y", "-loglevel", "error", "-i", video, "-i", track, "-filter_complex", f"[1:a]{af}[a]",
                "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest",
                "-movflags", "+faststart", out], check=True)
print(json.dumps({"out": out, "seconds": round(dur, 1)}))
