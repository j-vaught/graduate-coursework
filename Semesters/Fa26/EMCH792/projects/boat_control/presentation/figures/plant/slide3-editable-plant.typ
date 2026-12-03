#import "@preview/cetz:0.4.2": canvas, draw

#set page(width: auto, height: auto, margin: 0pt, fill: white)
#set text(font: "New Computer Modern", size: 13pt, fill: black)

#let blank-label(body) = context {
  let bounds = measure(body)
  box(width: bounds.width, height: bounds.height)
}

#let plant-schematic = canvas(length: 1pt, {
  import draw: *
  content((0, 0), (400, 300), image("slide3-editable-source-boat.png", width: 100%, height: 100%))
  let arrow = (end: "stealth", fill: black, stroke: black)
  // Forces act forward along the hull's five-degree launch heading.
  // The labels sit in clear water beside the stern.
  for (start, end, label-at, label) in (
    ((101, 197), (180, 204), (60, 210), [$T_p$]),
    ((112, 88), (191, 95), (66, 68), [$T_s$]),
  ) {
    line(start, end, stroke: 3.8pt + white)
    line(start, end, stroke: 1.4pt + black, mark: arrow)
    circle(start, radius: 2.4, fill: black, stroke: 0.7pt + white)
    content(label-at, blank-label(text(size: 17pt, label)))
  }
})

#plant-schematic
