#import "@preview/lilaq:0.6.0" as lq

#set page(width: auto, height: auto, margin: 4pt, fill: white)
#set text(font: "New Computer Modern", size: 12pt, fill: black)

#let truth = csv("data/calm-truth.csv", row-type: dictionary)
#let sensors = csv("data/calm-sensors.csv", row-type: dictionary)
#let col(rows, key) = rows.map(row => float(row.at(key)))
#let tick-label(value) = box(width: 26pt, align(right, text(size: 10pt)[#value]))
#let fixed-y-label(body) = lq.ylabel(box(width: 110pt, align(center, body)))
#let common = (
  width: 1.95in, height: 1.47in, xlim: (0, 24),
  xaxis: (ticks: (0, 6, 12, 18, 24)),
  grid: (stroke: 0.35pt + luma(84%)),
)
#let reference = (paint: luma(38%), thickness: 0.65pt, dash: "dotted")
#let dashed = (thickness: 1.25pt, dash: "dashed")
#let key = (radius: 0pt, fill: white, position: top + right)
#let signal(rows, field, label, stroke: 1.25pt) = lq.plot(
  col(rows, "time_s"), col(rows, field), label: label, mark: none, stroke: stroke,
)
#let states(field, label, target, limits, ticks, show-key: false, show-time: false) = lq.diagram(
  ..common, ylabel: fixed-y-label(label), ylim: limits,
  yaxis: (ticks: ticks.map(value => (value, tick-label(value))),),
  xlabel: if show-time { [Simulation time (s)] } else { none },
  legend: if show-key { key } else { none },
  lq.hlines(target, stroke: reference),
  signal(truth, field, [Gazebo truth]),
  signal(sensors, field, [Sensor estimate], stroke: dashed),
)

#grid(
  columns: (auto, auto, auto),
  align: top,
  column-gutter: 0.21in,
  row-gutter: 0.12in,
  states("cross_m", [Cross-track (m)], 0, (-0.04, 0.57), (0, 0.25, 0.5), show-key: true),
  states("heading_deg", [Heading error (°)], 0, (-9, 6), (-8, -4, 0, 4)),
  states("surge_m_s", [Surge (m/s)], 1, (-0.05, 1.1), (0, 0.5, 1)),
  states("sway_m_s", [Sway (m/s)], 0, (-0.04, 0.085), (-0.03, 0, 0.03, 0.06), show-time: true),
  states("yaw_rad_s", [Yaw rate (rad/s)], 0, (-0.24, 0.06), (-0.2, -0.1, 0), show-time: true),
  move(dy: -3.415pt, lq.diagram(
    ..common, xlabel: [Simulation time (s)],
    ylabel: fixed-y-label([Thrust (N)]),
    ylim: (-2, 40),
    yaxis: (ticks: (0, 10, 20, 30, 40).map(value => (value, tick-label(value))),),
    legend: key,
    signal(truth, "port_n", [Port]),
    signal(truth, "starboard_n", [Starboard], stroke: dashed),
  )),
)
