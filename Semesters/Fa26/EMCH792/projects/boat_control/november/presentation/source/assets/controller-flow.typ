#import "@preview/cetz:0.4.2": canvas, draw

#let controller-flow = canvas(length: 1cm, {
  import draw: *
  set-style(stroke: 0.9pt + black, content: (padding: 1pt))
  let arrow = (end: "stealth", fill: black, stroke: black)
  let node(x, label, accent: false) = {
    rect((x, 2), (x + 3.8, 3.3),
      fill: rgb("#F4F4F4"),
      stroke: 0.9pt + if accent { rgb("#73000A") } else { black })
    content((x + 1.9, 2.65), label)
  }
  node(0, [State estimate])
  node(5.6, [LQR + trim], accent: true)
  node(11.2, [Thrust mixer])
  node(16.8, [BlueBoat])

  for (x, label) in ((3.8, [$hat(x)$]), (9.4, [$F, N$]), (15, [$T_p, T_s$])) {
    line((x, 2.65), (x + 1.8, 2.65), mark: arrow)
    content((x + 0.9, 2.94), label, anchor: "south")
  }
  rect((7.6, 0), (13, 1.15), fill: white)
  content((10.3, 0.575), [GPS + IMU])
  line((18.7, 2), (18.7, 0.575), (13, 0.575), mark: arrow)
  line((7.6, 0.575), (1.9, 0.575), (1.9, 2), mark: arrow)
  line((1.9, 4.35), (1.9, 3.3), mark: arrow)
  content((1.9, 4.55), [Line + speed reference], anchor: "south")
})
