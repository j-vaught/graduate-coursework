#import "@preview/cetz:0.4.2": canvas, draw
#set page(width: auto, height: auto, margin: 5pt, fill: white)
#set text(font: "Arial", size: 10pt, fill: black)

#canvas(length: 1pt, {
  import draw: *
  let graphite = rgb("#364959")
  let wire = rgb("#8496A2")
  let blush = rgb("#F4E8EA")
  let garnet = rgb("#73000A")
  let slate = rgb("#DCE6EC")
  let x0 = 117
  let x1 = 190
  let x2 = 282
  let x3 = 353
  let inputs = (
    (145, 139, 133, 127, 121, 115),
    (101, 95),
    (81, 75, 69),
    (55, 49, 43),
    (29, 23),
  )
  let names = (
    [Three waypoints (x, y)],
    [Across / along error],
    [Next turn and distance],
    [Surge, sway, yaw rate],
    [Progress, distance left],
  )
  let hidden = (142, 119, 96, 71, 48, 25)
  let outs = (108, 62)
  let header(x, title, detail, side: "center") = {
    content((x,177), anchor: side, text(size: 10.4pt, weight: "bold", title))
    content((x,163), anchor: side, text(size: 9.6pt, detail))
  }
  header(0, [Navigation inputs], [16 normalized values], side: "west")
  header(x1, [Hidden layer 1], [128 tanh units])
  header(x2, [Hidden layer 2], [128 tanh units])
  header(353, [Output layer], [2 commands, ±10 N], side: "west")

  // Each displayed node connects to all displayed nodes in the adjacent layer.
  for ys in inputs {
    for y in ys {
      for h in hidden {
        line((x0,y), (x1,h), stroke: .29pt + wire)
      }
    }
  }
  for y in hidden {
    for h in hidden {
      line((x1,y), (x2,h), stroke: .36pt + wire)
    }
    for o in outs {
      line((x2,y), (x3,o), stroke: .48pt + graphite)
    }
  }

  for (ys, name) in inputs.zip(names) {
    let middle = (ys.first() + ys.last()) / 2
    content((0,middle), name, anchor: "west")
    line((x0 - 6, ys.first() + 2), (x0 - 8, ys.first() + 2),
         (x0 - 8, ys.last() - 2), (x0 - 6, ys.last() - 2),
         stroke: .65pt + graphite)
    for y in ys {
      rect((x0 - 2.0,y - 2.0), (x0 + 2.0,y + 2.0), fill: white, stroke: .65pt + graphite)
    }
  }
  for x in (x1,x2) {
    for h in hidden {
      rect((x - 4.3,h - 4.3), (x + 4.3,h + 4.3), fill: slate, stroke: .95pt + graphite)
    }
    // Vertical ellipsis indicates unpictured hidden units.
    for y in (80,83.5,87) {
      rect((x - .7,y - .7), (x + .7,y + .7), fill: graphite, stroke: none)
    }
  }
  for (y, name) in outs.zip(([Port thrust], [Starboard thrust])) {
    rect((x3 - 4.5,y - 4.5), (x3 + 4.5,y + 4.5), fill: blush, stroke: 1.35pt + garnet)
    line((x3 + 4.5,y), (x3 + 21,y), stroke: .9pt + black)
    line((x3 + 23,y), (x3 + 16.5,y + 2.4), (x3 + 18,y), (x3 + 16.5,y - 2.4),
         close: true, fill: black, stroke: none)
    content((x3 + 26,y), text(weight: "bold", size: 10pt, name), anchor: "west")
  }
})
