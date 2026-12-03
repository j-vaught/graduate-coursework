#import "@preview/lilaq:0.6.0" as lq

#set page(width: 24cm, height: 10.5cm, margin: 0pt, fill: white)
#set text(font: "New Computer Modern", size: 12pt, fill: black)

#let rows = csv("ppo-u3900-training-curve.csv").slice(1)
#let updates = rows.map(row => int(row.at(0)))
#let rms-cm = rows.map(row => float(row.at(1)))
#let mpc-cm = 4.625814400129199

#lq.diagram(
  width: 20cm,
  height: 7.2cm,
  xlim: (400, 4250),
  xaxis: (exponent: 0),
  yaxis: (exponent: 0),
  ylim: (4.35, 4.95),
  xlabel: [PPO updates],
  ylabel: [Mean active-leg RMS (cm)],
  grid: (stroke: 0.45pt + luma(86%), stroke-sub: none),
  legend: (position: top + right, radius: 0pt, stroke: 0.5pt + luma(65%), fill: white, inset: 0.25em),
  lq.plot(
    updates,
    rms-cm,
    label: [PPO],
    mark: "s",
    mark-size: 4pt,
    stroke: 2pt,
  ),
  lq.place(3950, 4.49, align: left, pad(0.35em)[4.49]),
  lq.plot(
    (500, 3900),
    (mpc-cm, mpc-cm),
    label: [MPC, same 200 routes],
    mark: none,
    stroke: (paint: auto, thickness: 1.5pt, dash: "dashed"),
  ),
)

#align(center)[#text(size: 9pt)[Each checkpoint scored on the unchanged 200-route development set.]]
