#import "@preview/lilaq:0.6.0" as lq

#let ticks-in-arial(values, ..args) = values.map(v => str(int(v)).replace("-", "−"))
#let axes(values) = (ticks: values, exponent: 0, format-ticks: ticks-in-arial)
#let styles = (
  ppo: (rgb("#1F77B4"), none),
  lqr: (rgb("#FF7F0E"), (6pt, 2.4pt)),
  pid: (rgb("#2CA02C"), (1.1pt, 1.6pt)),
  mpc: (rgb("#D62728"), (5.5pt, 2pt, 1pt, 2pt)),
)

#let chart(data, time, zoom: false, full-limits: ((-18, 2), (-13, 7)), full-ticks: ((-15, -10, -5, 0), (-10, -5, 0, 5))) = {
  let limits = if zoom { ((-14.5, -6.5), (-3.5, 4.5)) } else { full-limits }
  let ticks = if zoom { ((-14, -12, -10, -8), (-2, 0, 2, 4)) } else { full-ticks }
  let visible(x, y) = limits.at(0).first() <= x and x <= limits.at(0).last() and limits.at(1).first() <= y and y <= limits.at(1).last()
  let lines = ()
  let heads = ()
  for (arm, style) in styles {
    let track = data.tracks.at(arm)
    let passed = track.filter(sample => sample.first() <= calc.max(time, track.first().first()))
    let a = passed.last()
    let b = track.at(calc.min(passed.len(), track.len() - 1))
    let fraction = if a.first() == b.first() { 0 } else { (time - a.first()) / (b.first() - a.first()) }
    let x = a.at(1) + fraction * (b.at(1) - a.at(1))
    let y = a.at(2) + fraction * (b.at(2) - a.at(2))
    let xs = passed.map(p => p.at(1)) + (x,)
    let ys = passed.map(p => p.at(2)) + (y,)
    lines.push(lq.plot(xs, ys, label: upper(arm), mark: none,
      stroke: (paint: style.first(), thickness: 1.85pt, dash: style.last()), z-index: 2))
    if visible(x, y) {
      heads.push(lq.place(x, y, circle(radius: 3.4pt, fill: style.first(), stroke: 0.65pt + white), z-index: 5))
    }
  }
  lq.diagram(
    width: 348pt, height: 348pt, xlim: limits.at(0), ylim: limits.at(1),
    xaxis: axes(ticks.at(0)), yaxis: axes(ticks.at(1)),
    xlabel: [X (m)], ylabel: [Y (m)],
    grid: (stroke: .4pt + luma(87%), stroke-sub: none),
    legend: (position: if zoom { top + right } else { bottom + right },
      pad: 6pt, inset: 3.5pt, radius: 0pt, fill: white, stroke: .5pt + luma(69%), z-index: 11),
    ..lines,
    lq.plot(data.waypoints.map(p => p.first()), data.waypoints.map(p => p.last()),
      mark: none, label: [Planned route],
      stroke: (paint: black, thickness: 0.85pt, dash: (4pt, 3pt)), z-index: 3),
    ..heads,
  )
}
