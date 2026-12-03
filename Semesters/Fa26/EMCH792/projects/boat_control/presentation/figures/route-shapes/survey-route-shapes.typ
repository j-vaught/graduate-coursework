#import "@preview/cetz:0.5.3" as cetz
#set page(width: auto, height: auto, margin: 7pt, fill: white)
#set text(font: "Arial", size: 13pt, fill: black)

#let routes = json("appendix-course-shapes-routes.json").families
#let names = (
  straight: [Straight],
  gentle: [Gentle turn],
  hard: [Hard turn],
  multi: [Multi-turn],
  survey: [Survey],
  square_survey: [Square survey#linebreak() (test only)],
)
#let route-panel(route) = {
  let points = route.panel_waypoints_m.map(point => (float(point.at(0)), float(point.at(1))))
  let frame = route.panel_frame_m
  let panel-scale = calc.min(107 / (frame.at(2) - frame.at(0)), 85 / (frame.at(3) - frame.at(1))) * 1pt
  let square = route.family == "square_survey"
  let ink = if square { rgb("#73000A") } else { black }
  box(width: 119pt)[
    #block(width: 119pt, height: 91pt, inset: 0pt)[
      #align(center + horizon)[#cetz.canvas(length: panel-scale, padding: none, {
        import cetz.draw: *
        line(
          ..points, stroke: 2.5pt + ink,
          mark: (end: "stealth", fill: ink, stroke: none, length: 8pt, width: 6pt),
        )
        circle(points.first(), radius: 2.55pt / panel-scale, fill: ink, stroke: none)
      })]
    ]
    #v(3pt, weak: true)
    #align(center)[#text(size: 13pt, names.at(route.family))]
  ]
}

#grid(columns: (119pt, 119pt, 119pt), column-gutter: 8pt, row-gutter: 19pt, ..routes.map(route => route-panel(route)))
