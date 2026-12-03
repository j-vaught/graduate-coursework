#import "@preview/lilaq:0.6.0" as lq

#set page(width: auto, height: auto, margin: (x: 7pt, y: 7pt), fill: white)
#set text(font: "Arial", size: 12pt, fill: black)
#let d = json("render-data.json")
#let arm = sys.inputs.at("controller")
#let track = d.tracks.at(arm)
#let ink = if arm == "ppo" { rgb("#1F77B4") } else { rgb("#FF7F0E") }
#let axis-ticks(lim) = range(int(calc.ceil(lim.first())), int(calc.floor(lim.last())) + 1)
#let tick-text(ticks, ..args) = ticks.map(t => str(int(t)).replace("-", "−"))
#let axes(lim) = (ticks: axis-ticks(lim), exponent: 0, format-ticks: tick-text)
#let xy(points, axis) = points.map(p => p.at(axis))
#let heading-length = 0.046 * (d.x_limits_m.last() - d.x_limits_m.first())
#for (i, pos) in track.enumerate() {
  if i > 0 { pagebreak() }
  let x = pos.at(0)
  let y = pos.at(1)
  let visible = track.slice(0, i + 1)
  lq.diagram(
    width: 325pt, height: 325pt,
    xlim: d.x_limits_m, ylim: d.y_limits_m,
    xaxis: axes(d.x_limits_m), yaxis: axes(d.y_limits_m),
    xlabel: [Along inbound leg (m)], ylabel: [Left of inbound leg (m)],
    grid: (stroke: 0.4pt + luma(87%), stroke-sub: none),
    legend: none,
    lq.plot(xy(d.plan, 0), xy(d.plan, 1), mark: none,
      stroke: (paint: black, thickness: 1.05pt, dash: (4pt, 2.8pt))),
    lq.place(0, 0, circle(radius: 2.4pt, fill: black, stroke: 0.5pt + white)),
    if i > 0 { lq.plot(xy(visible, 0), xy(visible, 1), mark: none, stroke: 1.9pt + ink) },
    lq.plot((x, x + heading-length * pos.at(2)), (y, y + heading-length * pos.at(3)),
      mark: none, stroke: 1.8pt + ink),
    lq.place(x, y, circle(radius: 3.2pt, fill: ink, stroke: 0.65pt + white), z-index: 9),
  )
}
