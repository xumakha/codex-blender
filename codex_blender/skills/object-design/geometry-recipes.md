Native geometry remains unrestricted by subject. Choose exactly one custom mesh route:
- Explicit vertices and faces for arbitrary connected shapes.
- A bounded numeric mesh program, interpreted without eval/exec/import/file access.
- mesh.revolve={profile:[[0,0],[1,0],[1,2],[.9,2],[.9,.1],[0,.1]],segments:32,angle:360} for a thick open container. Coordinates are radius and Z. angle=270 makes a capped cutaway. The inner profile defines actual interior; a solid cylinder cannot hold visible contents.
Ellipsoid: kind=sphere, scale contains its local semiaxes. Curved or straight members: kind=curve with explicit local points, radius, mode=poly|bezier|nurbs. Repeated geometry shares content-addressed model data; appearance and transforms belong to each instance. Do not apply a parent transform twice.
Blender utilities also expose revolve_profile, hollow_vessel, evaluated_bounds, place_on_surface, align_anchors, create_pivot and parent_keep_world. These are app-owned helpers; model output is validated data, never unrestricted bpy code.
