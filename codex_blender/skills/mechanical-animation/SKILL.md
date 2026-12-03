# mechanical-animation

Identify stationary frame, actuator, moving part, joint axis, travel range, connected followers and collision envelope. Use explicit empty pivots or existing bones, local transforms and rigid positive scales. Rotate a moving part, not the entire assembly, unless whole-body travel is intended.
Relate coupled movements mathematically: rolling distance to wheel angle, actuator phase to follower displacement, fill height to cavity limits. Use explicit keyframes or bounded procedural math when presets do not fit. Avoid fake bending/stretching of rigid parts and separating connected pieces during motion.
Check joint alignment and extreme states, then actual frames at the functional event. Intentional interface overlap is permitted; do not claim a physical simulation if motion is an illustrative approximation.
