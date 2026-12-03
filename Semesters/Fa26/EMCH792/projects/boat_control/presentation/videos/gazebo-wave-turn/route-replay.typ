#import "../four-controller-turn/route-chart.typ": chart
#set page(width: auto, height: auto, margin: 7pt, fill: white)
#set text(font: "Arial", size: 11pt, fill: black)
#let data = json("replay.json")
#let zoom = sys.inputs.at("view", default: "full") == "turn"
#let selected = sys.inputs.at("frame", default: "all")
#let total-time = calc.max(..data.tracks.values().map(track => track.last().first()))
#let count = 240
#let seconds-per-frame = total-time / (count - 1)
#let frames = if selected == "all" { range(count) } else { (int(selected),) }
#let xs = data.tracks.values().map(track => track.map(p => p.at(1))).flatten()
#let ys = data.tracks.values().map(track => track.map(p => p.at(2))).flatten()
#let standard = ((-18, 2), (-13, 7))
#let all-fit = calc.min(..xs) >= -17.8 and calc.max(..xs) <= 1.8 and calc.min(..ys) >= -12.8 and calc.max(..ys) <= 6.8
#let full-limits = if all-fit { standard } else {
  let xb = (calc.min(-17, ..xs), calc.max(1, ..xs))
  let yb = (calc.min(-12, ..ys), calc.max(6, ..ys))
  let span = 5 * calc.ceil((calc.max(xb.last()-xb.first(), yb.last()-yb.first()) + 2) / 5)
  (xb, yb).map(bounds => {
    let start = calc.floor((bounds.last() + bounds.first() - span) / 2)
    (start, start + span)
  })
}
#let tick-step = if full-limits.first().last() - full-limits.first().first() > 30 { 10 } else { 5 }
#let full-ticks = full-limits.map(b => range(int(calc.ceil(b.first() / tick-step) * tick-step), int(b.last()) + 1, step: tick-step))
#for (n,i) in frames.enumerate() {
  if n > 0 { pagebreak() }
  chart(data, calc.min(total-time, i * seconds-per-frame), zoom: zoom, full-limits: full-limits, full-ticks: full-ticks)
}
