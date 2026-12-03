#import "route-chart.typ": chart
#set page(width: auto, height: auto, margin: 7pt, fill: white)
#set text(font: "Arial", size: 11pt, fill: black)
#let data = json("replay.json")
#let zoom = sys.inputs.at("view", default: "full") == "turn"
#let total-time = calc.max(..data.tracks.values().map(track => track.last().first()))
#let count = 200
#let frame-index = sys.inputs.at("frame", default: "all")
#let frames = if frame-index == "all" { range(count) } else { (int(frame-index),) }
#for (n, i) in frames.enumerate() {
  if n > 0 { pagebreak() }
  chart(data, i * total-time / (count - 1), zoom: zoom)
}
