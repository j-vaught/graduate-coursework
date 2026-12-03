#import "@preview/lilaq:0.6.0" as lq

#set page(width: auto, height: auto, margin: 4pt, fill: white)
#set text(font: "New Computer Modern", size: 12pt, fill: black)

#let rows = csv("data/side-wave.csv", row-type: dictionary)
#let col(key) = rows.map(row => float(row.at(key)))
#let time = col("time_s")
#let band = (paint: luma(36%), thickness: 0.75pt, dash: "dashed")

#lq.diagram(
  width: 4.25in, height: 3.00in,
  xlim: (0, 24), ylim: (-0.36, 0.60),
  xaxis: (ticks: (0, 4, 8, 12, 16, 20, 24)),
  yaxis: (ticks: (-0.3, -0.1, 0, 0.1, 0.3, 0.5)),
  xlabel: [Simulation time (s)], ylabel: [Cross-track error (m)],
  grid: (stroke: 0.35pt + luma(84%)),
  legend: (radius: 0pt, fill: white, position: top + right),
  lq.hlines(-0.10, 0.10, stroke: band),
  lq.plot(time, col("calm_m"), label: [Calm], mark: none, stroke: 1.35pt),
  lq.plot(time, col("side_m"), label: [90° waves, 1 Hz, gain 15], mark: none, stroke: 1.35pt),
)
