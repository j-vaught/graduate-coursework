#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-$ROOT/controllers-three-up.rebuilt.mp4}"

ffmpeg -hide_banner -loglevel error -y \
  -ss 2 -i "$ROOT/masters/open_marked.mp4" \
  -ss 2 -i "$ROOT/masters/pid_marked.mp4" \
  -ss 2 -i "$ROOT/masters/lqr_marked.mp4" \
  -filter_complex "[0:v]drawbox=x=205:y=155:w=265:h=145:color=0x5ea2c2:t=fill,crop=640:360:320:190,scale=640:360:flags=lanczos,fps=30,setsar=1[a];[1:v]drawbox=x=205:y=155:w=265:h=145:color=0x5ea2c2:t=fill,crop=640:360:320:190,scale=640:360:flags=lanczos,fps=30,setsar=1[b];[2:v]drawbox=x=205:y=155:w=265:h=145:color=0x5ea2c2:t=fill,crop=640:360:320:190,scale=640:360:flags=lanczos,fps=30,setsar=1[c];[a][b][c]hstack=inputs=3,format=yuv420p[out]" \
  -map "[out]" -t 8 -an -c:v libx264 -preset veryfast -crf 19 \
  -pix_fmt yuv420p -movflags +faststart "$OUT"
