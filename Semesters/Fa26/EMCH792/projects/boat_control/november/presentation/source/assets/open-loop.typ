#import "@preview/lilaq:0.6.0" as lq

#set page(width: auto, height: auto, margin: 4pt, fill: white)
#set text(font: "New Computer Modern", size: 12pt, fill: black)

#let read(path) = csv(path, row-type: dictionary)
#let col(rows, key) = rows.map(row => float(row.at(key)))
#let surge = read("data/surge-step.csv")
#let pulse = read("data/differential-pulse.csv")
#let decay = read("data/free-decay.csv")
#let common = (width: 2.08in, height: 2.48in, grid: (stroke: 0.35pt + luma(84%)))
#let event = (paint: luma(37%), thickness: 0.65pt, dash: "dashed")
#let signal(rows, time, response, label: none) = lq.plot(
  col(rows, time), col(rows, response), label: label, mark: none, stroke: 1.35pt,
)

#grid(
  columns: (auto, auto, auto),
  gutter: 0.19in,
  lq.diagram(
    ..common, xlim: (0, 10), ylim: (-0.16, 5),
    xaxis: (ticks: (0, 2, 4, 6, 8, 10)), yaxis: (ticks: (0, 1, 2, 3, 4, 5)),
    xlabel: [Time (s)], ylabel: [Surge (m/s)],
    lq.vlines(1, stroke: event),
    signal(surge, "time_s", "surge_m_s"),
  ),
  lq.diagram(
    ..common, xlim: (0, 7), ylim: (-2, 0.12),
    xaxis: (ticks: (0, 1, 2, 3, 4, 5, 6, 7)), yaxis: (ticks: (-2, -1.5, -1, -0.5, 0)),
    xlabel: [Time (s)], ylabel: [Yaw rate (rad/s)],
    lq.vlines(1, 2, stroke: event),
    signal(pulse, "time_s", "yaw_rad_s"),
  ),
  lq.diagram(
    ..common, xlim: (0, 10), ylim: (-0.03, 1.05),
    xaxis: (ticks: (0, 2, 4, 6, 8, 10)), yaxis: (ticks: (0, 0.25, 0.5, 0.75, 1)),
    xlabel: [Time (s)], ylabel: [Rate / initial rate],
    legend: (radius: 0pt, fill: white, position: top + right),
    signal(decay, "elapsed_s", "surge_ratio", label: [Surge]),
    signal(decay, "elapsed_s", "sway_ratio", label: [Sway]),
    signal(decay, "elapsed_s", "yaw_ratio", label: [Yaw]),
  ),
)
