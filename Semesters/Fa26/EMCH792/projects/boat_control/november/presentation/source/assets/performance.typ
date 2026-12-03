#import "@preview/lilaq:0.6.0" as lq

#set page(width: 630pt, height: auto, margin: 2pt, fill: white)
#set text(font: "New Computer Modern", size: 9pt, fill: black)

#let data = csv("data/performance.csv", row-type: dictionary)
#let row(key) = data.find(item => item.at("metric") == key)
#let value(item, key) = float(item.at(key))
#let gridline = (stroke: 0.3pt + luma(88%))
#let target-stroke = (paint: luma(30%), thickness: 0.8pt, dash: "dashed")
#let yticks(items) = items.map(item => (
  item.at(0),
  box(width: 28pt, align(right)[#item.at(1)]),
))
#let categories(calm, side) = (
  ticks: (
    (0, [Calm\ #calm]),
    (1, [Waves\ #side]),
  ),
  subticks: none,
)

#let panel(key, heading, y-limit, ticks, target: none, ns: false) = {
  let item = row(key)
  lq.diagram(
    width: 2.05in,
    height: 1.35in,
    title: lq.title(text(size: 8.5pt)[#heading], pad: 4pt),
    xlim: (-0.5, 1.5),
    ylim: (0, y-limit),
    xaxis: categories(item.at("calm"), if ns { [Unsettled] } else { item.at("side") }),
    yaxis: (ticks: yticks(ticks)),
    grid: gridline,
    ..(if target == none { () } else { (lq.hlines(target, stroke: target-stroke),) }),
    lq.bar((0,), (value(item, "calm"),), width: 42%),
    lq.bar((1,), (if ns { 0 } else { value(item, "side") },), width: 42%),
  )
}

#align(center + horizon)[
  #show: lq.layout
  #grid(
    columns: (1fr, 1fr, 1fr),
    rows: (auto, auto),
    column-gutter: 4pt,
    row-gutter: 8pt,
    panel("cross_settle", [Cross-track settle (s)], 10, ((0, [0]), (2.5, [2.5]), (5, [5]), (7.5, [7.5]), (10, [10])), ns: true),
    panel("surge_settle", [Surge settle (s)], 2, ((0, [0.0]), (0.5, [0.5]), (1, [1.0]), (1.5, [1.5]), (2, [2.0])),),
    panel("surge_overshoot", [Surge overshoot (%)], 12, ((0, [0]), (2.5, [2.5]), (5, [5]), (7.5, [7.5]), (10, [10])), target: 10),
    panel("cross_mean", [Abs. mean cross-track error (m)], 0.14, ((0, [0.00]), (0.05, [0.05]), (0.10, [0.10])), target: 0.10),
    panel("surge_mean", [Abs. mean speed error (m/s)], 0.06, ((0, [0.00]), (0.02, [0.02]), (0.04, [0.04])), target: 0.05),
    panel("peak_thrust", [Peak thrust (N)], 42, ((0, [0]), (10, [10]), (20, [20]), (30, [30]), (40, [40])), target: 40),
  )
]
