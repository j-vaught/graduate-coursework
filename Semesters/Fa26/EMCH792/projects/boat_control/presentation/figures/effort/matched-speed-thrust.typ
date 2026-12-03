#import "@preview/lilaq:0.6.0" as lq
#set page(width: 5.74in, height: auto, margin: 8pt, fill: white)
#set text(font: "Arial", size: 10pt, fill: black)
#set align(center)
#show: lq.layout

#let d = json("matched-u03900-effort-data.json")
#let ppo-only = sys.inputs.at("ppo-only", default: "false") == "true"
#let ppo-pen = (paint: rgb("#1F77B4"), thickness: 1.35pt)
#let mpc-pen = (paint: rgb("#FF7F0E"), thickness: 1.35pt, dash: (4pt, 2pt))
#let tick-label(value) = {
  let tenths = int(calc.round(10 * value))
  let magnitude = calc.abs(tenths)
  let decimal = calc.rem(magnitude, 10)
  let number = str(calc.quo(magnitude, 10))
  if decimal != 0 { number += "." + str(decimal) }
  if tenths < 0 { "−" + number } else { number }
}
#let x-ticks(ticks, ..args) = ticks.map(tick-label)
// All three panels reserve the same space for their tick labels.
#let y-ticks(ticks, ..args) = ticks.map(value => box(width: 18pt, align(right, tick-label(value))))
#let panel(ylabel, field, ylim, yticks, xlabel: none) = {
  lq.diagram(
    width: 4.64in, height: 1.04in,
    xlim: (14, 25), ylim: ylim,
    xlabel: xlabel, ylabel: ylabel,
    xaxis: (ticks: (14, 16, 18, 20, 22, 24, 25), format-ticks: x-ticks),
    yaxis: (ticks: yticks, format-ticks: y-ticks),
    grid: (stroke: 0.35pt + luma(86%)), legend: none,
    lq.plot(d.series.ppo.time_s, d.series.ppo.at(field), stroke: ppo-pen, mark: none),
    if not ppo-only { lq.plot(d.series.mpc.time_s, d.series.mpc.at(field), stroke: mpc-pen, mark: none) },
  )
}
#let legend = grid(
  columns: (20pt, auto, 20pt, auto), column-gutter: (4pt, 15pt, 4pt),
  align: left + horizon,
  line(length: 20pt, stroke: ppo-pen), [PPO (update 3,900)],
  line(length: 20pt, stroke: mpc-pen), [MPC],
)
#grid(columns: (1fr,), row-gutter: 6pt,
  ..(if ppo-only { () } else { (text(size: 15pt, weight: "bold")[Matched speed and thrust], legend) }),
  text(size: 9pt)[Calm planar simulation, square survey#if not ppo-only [, seed #d.seed]],
  panel([Planar boat speed (m/s)], "speed_m_s", (0, 0.75), (0, 0.2, 0.4, 0.6)),
  panel([Port thrust (N)], "port_n", (-11, 11), (-10, 0, 10)),
  panel([Starboard thrust (N)], "starboard_n", (-11, 11), (-10, 0, 10), xlabel: [Simulation time (s)]),
)
