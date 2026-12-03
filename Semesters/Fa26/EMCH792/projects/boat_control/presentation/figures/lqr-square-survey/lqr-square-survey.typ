#import "@preview/lilaq:0.6.0" as lq

#set page(width: 7.1in, height: auto, margin: 8pt, fill: white)
#set text(font: "Arial", size: 9pt, fill: black)
#set align(center)
#show: lq.layout

#let data = json("trajectory.json")
#let green = rgb("#2CA02C")
#let artwork = sys.inputs.at("labels", default: "on") == "off"
#let label(body) = if artwork {
  context {
    let bounds = measure(body)
    box(width: bounds.width, height: bounds.height)
  }
} else { body }
#let tick-format(ticks, ..parameters) = {
  // These axes use whole metres or tenths. Plain text keeps every tick in Arial.
  let tenths = ticks.map(tick => int(calc.round(10 * tick)))
  let fractional = tenths.any(value => calc.rem(value, 10) != 0)
  tenths.map(value => {
    let magnitude = calc.abs(value)
    let number = str(calc.quo(magnitude, 10))
    if fractional { number += "." + str(calc.rem(magnitude, 10)) }
    label(if value < 0 { "−" + number } else { number })
  })
}
#let coord(points, axis) = points.map(point => point.at(axis))
#let panel(title, zoom: false) = {
  let plan = if zoom { data.zoom_plan } else { data.plan }
  let track = if zoom { data.track.zoom_points } else { data.track.points }
  let corner = if zoom { (0, 0) } else { data.corner }
  let closest = if zoom { data.track.closest } else { data.closest_pass.xy_m }
  let span = data.zoom_half_range_m
  let axes = (format-ticks: tick-format)
  stack(dir: ttb, spacing: 4pt,
    lq.diagram(width: 3in, height: 3in,
      xlim: if zoom { (-span, span) } else { data.xlim },
      ylim: if zoom { (-span, span) } else { data.ylim },
      xaxis: axes, yaxis: axes,
      xlabel: label(if zoom { [Along inbound leg (m)] } else { [East (m)] }),
      ylabel: label(if zoom { [Left of inbound leg (m)] } else { [North (m)] }),
      grid: (stroke: 0.35pt + luma(86%)),
      legend: (position: top + left, pad: 4pt, fill: white, radius: 0pt),
      lq.plot(coord(plan, 0), coord(plan, 1), mark: none, label: label([Planned route]),
        stroke: (paint: black, thickness: 0.9pt, dash: (2pt, 1.7pt)), z-index: 7),
      lq.plot(coord(track, 0), coord(track, 1), mark: none, label: label([LQR]),
        stroke: (paint: green, thickness: 1.35pt, dash: (1pt, 1.5pt)), z-index: 6),
      lq.place(..corner, circle(radius: 2.6pt, fill: black, stroke: 0.55pt + white), z-index: 9),
      lq.place(..closest, circle(radius: 2.15pt, fill: green, stroke: 0.5pt + white), z-index: 10),
    ),
    align(center, label(text(weight: "bold", title))),
  )
}

#grid(columns: (1fr, 1fr), column-gutter: 10pt,
  panel([Complete scan]), panel([First right-angle turn], zoom: true))
