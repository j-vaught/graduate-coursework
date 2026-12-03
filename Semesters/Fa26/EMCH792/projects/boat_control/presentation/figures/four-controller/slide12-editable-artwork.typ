#import "@preview/lilaq:0.6.0" as lq

#set page(width: 7.1in, height: auto, margin: 8pt, fill: white)
#set text(font: "New Computer Modern", size: 9pt, fill: black)
#set align(center)
#show: lq.layout
#let blank-label(body) = context {
  let bounds = measure(body)
  box(width: bounds.width, height: bounds.height)
}
#let blank-ticks(ticks, ..parameters) = {
  let labels = lq.tick-format.linear(ticks, ..parameters)
  labels.labels = labels.labels.map(blank-label)
  labels
}
#let d = json("slide12-square-data.json")
#let colors = (rgb("#3F90DA"), rgb("#FFA90E"), rgb("#2CA02C"), rgb("#D62728"))
#let dashes = ((none), (4pt, 2pt), (1pt, 1.5pt), (5pt, 2pt, 1pt, 2pt))
#let labels = ("PPO (U3900)", "MPC", "LQR", "PID")
#let arms = ("ppo", "mpc", "lqr", "pid")
#let plan-pen = (paint: black, thickness: 0.9pt, dash: (2pt, 1.7pt))
#let traj-pen(i) = (paint: colors.at(i), thickness: 1.35pt, dash: dashes.at(i))
#let panel(title, zoom: false) = {
  let plan = if zoom { d.zoom_plan } else { d.plan }
  let coords(points, axis) = points.map(p => p.at(axis))
  let range = d.zoom_half_range_m
  let limx = if zoom { (-range, range) } else { let xs = coords(d.plan, 0); let ys = coords(d.plan, 1); let allx = xs + arms.map(a => coords(d.traces.at(a).points, 0)).flatten(); let mid = (calc.min(..allx) + calc.max(..allx))/2; let half = calc.max((calc.max(..allx)-calc.min(..allx))/2, (calc.max(..ys)-calc.min(..ys))/2) + 1.2; (mid - half, mid + half) }
  let limy = if zoom { (-range, range) } else { let xs = coords(d.plan, 0); let ys = coords(d.plan, 1); let allx = xs + arms.map(a => coords(d.traces.at(a).points, 0)).flatten(); let mid = (calc.min(..ys) + calc.max(..ys))/2; let half = calc.max((calc.max(..allx)-calc.min(..allx))/2, (calc.max(..ys)-calc.min(..ys))/2) + 1.2; (mid - half, mid + half) }
  let curves = arms.enumerate().map(((i, arm)) => {
    let pts = if zoom { d.traces.at(arm).zoom_points } else { d.traces.at(arm).points }
    lq.plot(coords(pts, 0), coords(pts, 1), stroke: traj-pen(i), mark: none, label: blank-label(labels.at(i)), z-index: 4+i)
  })
  let corner = if zoom { lq.place(0, 0, circle(radius: 2.6pt, fill: black, stroke: 0.55pt + white), z-index: 9) } else { lq.place(d.corner.at(0), d.corner.at(1), circle(radius: 2.6pt, fill: black, stroke: 0.55pt + white), z-index: 9) }
  let planplot = lq.plot(coords(plan, 0), coords(plan, 1), stroke: plan-pen, mark: none, label: blank-label([Planned route]), z-index: 7)
  let closest = arms.enumerate().map(((i, arm)) => {
    let p = if zoom { d.traces.at(arm).closest } else { d.traces.at(arm).points.at(d.closest_passes.at(arm).point_index) }
    lq.place(p.at(0), p.at(1), circle(radius: 2.15pt, fill: colors.at(i), stroke: 0.5pt + white), z-index: 10)
  })
  stack(dir: ttb, spacing: 4pt,
    lq.diagram(width: 3.0in, height: 3.0in, xlim: limx, ylim: limy, xaxis: (format-ticks: blank-ticks), yaxis: (format-ticks: blank-ticks),
      xlabel: blank-label(if zoom { [Along inbound leg (m)] } else { [East (m)] }),
      ylabel: blank-label(if zoom { [Left of inbound leg (m)] } else { [North (m)] }),
      grid: (stroke: 0.35pt + luma(86%)),
      legend: (position: top + left, pad: 4pt, fill: white, radius: 0pt),
      planplot, ..curves, corner, ..closest),
    align(center, blank-label(text(weight: "bold", title))))
}
#grid(columns: (1fr, 1fr), column-gutter: 10pt, panel([Complete scan]), panel([First right-angle turn], zoom: true))
