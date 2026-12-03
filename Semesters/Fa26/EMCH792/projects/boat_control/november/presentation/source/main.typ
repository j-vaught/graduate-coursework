#import "black_angular_ncm.typ": black-angular-frame, navigation-sections, slide
#import "assets/plant-schematic.typ": plant-schematic
#import "assets/controller-flow.typ": controller-flow

#set document(title: "BlueBoat Line Tracking with LQR", author: "J.C. Vaught")

#show: black-angular-frame.with(config: (
  title: "BlueBoat Line Tracking with LQR",
  subtitle: "EMCH 792 · Project Presentation 2",
  authors: "J.C. Vaught",
  institution: "Mechanical Engineering · Advisor Dr. Yi Wang",
  date: "November 12, 2026",
  footer-content-1: "J.C. Vaught",
  footer-content-2: "EMCH 792",
  footer-content-3: "BlueBoat Line Tracking",
  primary-color: black,
  secondary-color: rgb("#E6E6E6"),
  background-color: white,
  font-color: black,
  TOC: false,
  content-center: 0.5,
  content-upper-padding: 0.035,
  content-lower-padding: 0.035,
))

#navigation-sections("Problem", "Plant", "Design", "Results", "Discussion")

#let panel(title, section, body) = slide(title: title, section: section, show-title-band: true)[
  #set text(font: "New Computer Modern", size: 16pt)
  #set par(justify: false, leading: 0.43em, spacing: 0.62em)
  #body
]
#let small(body) = text(size: 13pt, body)
#let caption(body) = text(size: 11.5pt, body)
#let drawing(body, size: 13pt) = align(center)[#set text(font: "New Computer Modern", size: size); #body]
#let chart(path, width: 100%, height: auto) = align(center, image(path, width: width, height: height, fit: "contain"))

#panel("General Project Overview", "Problem")[
  #grid(columns: (61%, 1fr), column-gutter: 23pt, align: horizon, [
    #image("assets/blueboat-closeup.png", width: 100%, height: 260pt, fit: "contain")
  ], [
    #text(size: 20pt)[Hold a straight line at $1.0$ m/s.]
    #v(11pt)

    The twin-thruster BlueBoat uses total thrust to set speed and differential thrust to steer.

    I test the hull in Gazebo, derive the linear quadratic regulator (LQR) from the hull physics, and close the loop with onboard navigation sensors.
  ])
]

#panel("System to be Controlled", "Plant")[
  #grid(columns: (2fr, 1fr), column-gutter: 18pt, align: horizon, [
    #drawing(plant-schematic, size: 13pt)
  ], [
    #set text(size: 12.5pt)
    #text(weight: "bold")[Two thrust inputs]

    Port $T_p$ · starboard $T_s$.
    $
      F = T_p + T_s
    $
    $
      N = -b_p T_p + b_s T_s
    $

    #text(weight: "bold")[Five tracking states]

    $e_y$ lateral error · $e_psi$ heading error. $u$ surge · $v$ sway · $r$ yaw rate.

    #v(5pt)
    #text(weight: "bold")[Sensor outputs]

    GPS position and velocity. IMU rotation rate.

    #v(5pt)
    #text(weight: "bold")[Hull parameters]

    $m = 25.51$ kg. $I_z = 4.385$ kg·m².

    $b_p = 0.2940$ m. $b_s = 0.2948$ m.
  ])
]

#panel("Open-Loop Dynamics Exploration", "Plant")[
  #chart("assets/open-loop.pdf")
  #v(5pt)
  #grid(columns: (1fr, 1fr, 1fr), align: center, column-gutter: 12pt,
    caption[Surge step. $40$ N per thruster.],
    caption[Yaw pulse. $40$ N port and $-20$ N starboard for $1$ s.],
    caption[Free decay. Each velocity starts at $1$ in its own units.],
  )
]

#panel("Control Problem to be Solved", "Design")[
  #grid(columns: (62%, 1fr), column-gutter: 20pt, align: horizon, [
    #image("assets/calm-tracking.png", width: 100%, height: 280pt, fit: "contain")
  ], [
    #text(size: 15pt, weight: "bold")[Tracking requirements]
    #v(8pt)
    #set text(size: 13pt)
    #grid(
      columns: (1fr, auto),
      column-gutter: 8pt,
      row-gutter: 9pt,
      [Surge reference], [$1.00$ m/s],
      [Cross-track band], [$plus.minus 0.10$ m],
      [Surge speed band], [$plus.minus 0.05$ m/s],
      [Surge overshoot], [$< 10%$],
      [Thrust per side], [$-20$ to $+40$ N],
    )
    #v(11pt)
    #line(length: 100%, stroke: 0.6pt + luma(70))
    #v(4pt)
    #caption[
      Recover from $0.50$ m of lateral error and $5°$ of heading error within a $24$ s run.
      Test in calm water and in $1$ Hz side waves.
    ]
  ])
]

#panel("State-Space Model and LQR Formulation", "Design")[
  #grid(columns: (2fr, 1fr), column-gutter: 16pt, align: horizon, [
    #set text(size: 14pt)
    #set math.mat(gap: 0.42em)
    $
      x = [e_y, e_psi, u - U, v, r]^T, quad w = [Delta F, Delta N]^T
    $
    $
      dot(x) = A x + B w
    $
    $
      A = mat(
        0, 1, 0, 1, 0;
        0, 0, 0, 0, 1;
        0, 0, -0.47048, 0, -0.00018;
        0, 0, 0, -1.37223, -0.98634;
        0, 0, 0, 0, -1.82452;
      ), quad
      B = mat(0, 0; 0, 0; 0.03921, 0; 0, 0; 0, 0.22807;)
    $
    #v(5pt)
    $
      J = sum_(k=0)^infinity (x_k^T Q x_k + w_k^T R w_k)
    $
    $
      Q = "diag"(1.778, 5.252, 8.163, 8.163, 4.000)
    $
    $
      R = "diag"(0.0025, 0.0400)
    $
  ], [
    #block(stroke: (left: 0.7pt + luma(70)), inset: (left: 15pt), [
      #set text(size: 13.5pt)
      #text(weight: "bold")[Hull physics]

      Linearize about straight motion at $U = 1$ m/s. Hold heave, roll, and pitch fixed. The drag slope sets surge damping and yaw rate drives sway through $-U r$.

      At rest, velocities decay and pose is neutral. At forward trim, a fixed heading error causes unbounded lateral drift.

      #text(weight: "bold")[Digital controller]

      Hold each input for $0.05$ s. The cost penalizes tracking errors through $Q$ and force and moment corrections through $R$.
    ])
  ])
]

#panel("LQR Controller Design", "Design")[
  #drawing(controller-flow, size: 14pt)
  #v(13pt)
  #text(size: 17pt)[
    $
      mat(F; N) = mat(10 thin "N"; 0 thin "N·m") - K hat(x)_k
      quad (20 thin "Hz")
    $
  ]
  #text(size: 14pt)[
    $
      K = mat(
        0.00063, 0.00256, 43.79548, 0.00035, -0.00095;
        6.27173, 22.89967, -0.00030, 2.84006, 10.12260;
      )
    $
  ]
  #v(5pt)
  #align(center, small[$Q$ normalizes state errors. $R$ penalizes force and yaw-moment corrections.])
]

#panel("Closed-Loop Results", "Results")[
  #chart("assets/closed-loop.pdf")
]

#panel("Performance Metrics", "Results")[
  #chart("assets/performance.pdf")
]

#panel("Limitations of the LQR Design", "Results")[
  #grid(columns: (59%, 1fr), column-gutter: 19pt, align: horizon, [
    #chart("assets/side-wave.pdf")
  ], [
    #set text(size: 13.5pt)
    #text(weight: "bold")[Side waves break line tracking.]

    At $1$ Hz and $+90°$ with amplitude gain $15$, cross-track error finishes at $0.162$ m. Neither thruster saturates.

    #text(weight: "bold")[The heading estimate drifts.]

    Estimated and true heading differ by $9.1°$ at the end. Wave motion during gyro calibration is one possible cause.

    #text(weight: "bold")[Learn a heading correction.]

    Train on GPS and IMU histories, then test the correction on unseen waves with the same LQR and force limits.
  ])
]

#panel("Discussion", "Discussion")[
  The physics-derived LQR brings the BlueBoat onto the line in calm water using onboard GPS and IMU feedback. Side waves preserve speed tracking but prevent the boat from staying within the lateral band.

  #v(17pt)
  #line(length: 100%, stroke: 0.8pt + black)
  #v(17pt)

  The next test is to separate errors in the heading estimate from direct wave forcing on the hull.

  Would a better heading estimate recover the line with the same gain? How much wave motion can the controller handle before the force limits become the main constraint?
]
