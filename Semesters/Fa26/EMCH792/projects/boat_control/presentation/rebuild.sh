#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
build_videos=0
if [[ "${1:-}" == "--videos" ]]; then
  out="$root/build"
  build_videos=1
else
  out="${1:-$root/build}"
  if [[ "${2:-}" == "--videos" ]]; then build_videos=1; fi
fi
mkdir -p "$out"

need() {
  command -v "$1" >/dev/null 2>&1 || { printf 'Missing required command: %s\n' "$1" >&2; exit 1; }
}

need typst

compile_figure() {
  local source="$1" dest="$2"
  typst compile "$root/$source" "$out/$dest.pdf"
}

compile_figure figures/plant/slide3-editable-plant.typ slide3-plant
compile_figure figures/lqr-feedback/lqr-feedback.typ slide4-lqr-feedback
compile_figure figures/lqr-square-survey/lqr-square-survey.typ slide5-lqr-survey
compile_figure figures/ppo-actor/blueboat-ppo-actor-arial.typ slide6-ppo-actor
compile_figure figures/route-shapes/survey-route-shapes.typ slide7-course-shapes
compile_figure figures/training-curve/ppo-u3900-training-curve.typ slide7-training-curve
typst compile --input ppo-only=true "$root/figures/effort/matched-speed-thrust.typ" "$out/slide8-ppo-effort.pdf"
compile_figure figures/four-controller/slide12-editable-artwork.typ slide12-four-controller

if (( build_videos == 0 )); then
  printf 'Figure sources compiled. Pass --videos as the second argument to rebuild video sources.\n'
  exit 0
fi

need python3
need pdftoppm
need pdfinfo
need ffmpeg

# Slide 4 is a three-panel composite made from the archived Gazebo edit masters.
"$root/videos/classical/rebuild_controllers_three_up.sh" "$out/slide4-classical-controls.mp4"

pdf_to_video() {
  local pdf="$1" out_video="$2" work="$3" fps="$4" width="$5" height="$6"
  pdftoppm -png -r 144 "$pdf" "$work/frame"
  local pages digits
  pages="$(pdfinfo "$pdf" | awk '/^Pages:/ {print $2}')"
  digits=2
  if (( pages >= 100 )); then digits=3; fi
  if (( pages >= 1000 )); then digits=4; fi
  ffmpeg -hide_banner -loglevel error -y -framerate "$fps" \
    -i "$work/frame-%0${digits}d.png" -vf "scale=${width}:${height}:flags=lanczos,format=yuv420p" \
    -c:v libx264 -preset medium -crf 20 -movflags +faststart "$out_video"
}

render_pdf_video() {
  local source_dir="$1" tex="$2" name="$3" view="$4" fps="$5" width="$6" height="$7"
  local work="$out/video-work/$name"
  mkdir -p "$work"
  local -a inputs=(--root "$root/videos" --input "view=$view")
  typst compile "${inputs[@]}" "$root/$source_dir/$tex" "$work/frames.pdf"
  pdf_to_video "$work/frames.pdf" "$out/$name.mp4" "$work" "$fps" "$width" "$height"
}

# Slide 8 playback is regenerated from the archived 1a2a133 PPO/MPC matched-turn data.
local="$root/videos/matched-turn"
work="$out/video-work/slide8-ppo-turn"
mkdir -p "$work"
python3 "$local/prepare_replay.py" "$local/data" "$work"
cp "$local/turn-clip.typ" "$work/"
typst compile --input controller=ppo --root "$work" "$work/turn-clip.typ" "$work/frames.pdf"
pdf_to_video "$work/frames.pdf" "$out/slide8-ppo-turn.mp4" "$work" 20 1080 1066

# The four route clips use the archived replay JSON inputs; full and close-up views share each replay.
render_pdf_video videos/four-controller-turn route-replay.typ slide9-four-controller-full \
  full 20 1080 1080
render_pdf_video videos/four-controller-turn route-replay.typ slide9-four-controller-turn \
  turn 20 1080 1080
render_pdf_video videos/gazebo-wave-turn route-replay.typ slide10-wave-full \
  full 20 1080 1080
render_pdf_video videos/gazebo-wave-turn route-replay.typ slide10-wave-turn \
  turn 20 1080 1080

printf 'Figure sources and selected video replays compiled under %s.\n' "$out"
