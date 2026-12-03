# camera-direction

Choose the camera from what must be understood: establish context briefly, show actor and target for interaction, close up on a mechanism, or use side/top/cutaway for spatial explanation. Keep explanatory cameras stable unless tracking has a concrete purpose.
For auto framing, explicitly declare camera.subjects as the focal object/root names. Fit evaluated bounds of those objects and descendants across key motion times; exclude large terrain and decoration. Empty subjects preserves legacy all-object framing. Check the actual vertical aspect ratio and caption safe area. Perspective framing must also consider depth and lens; never apply an orthographic formula to perspective.
Use actual rendered images to detect occlusion and clipped important parts. Frustum overlap alone is not visibility, identity or readability. Do not accept a tiny primary subject merely because its bounds intersect the frame.
