# Frame Studio — runtime Blender intelligence

Bổ sung 09/12/2026: [học từ t04 và tối ưu context/motion](T04_LEARNING.md).
Benchmark offline trên video 7 cảnh: task dàn ý giảm 82,63% byte, JSON motion giảm
37,10% byte và khôi phục layout chính xác. Đây chưa phải số đo tiết kiệm token A/B.

Ngày kiểm tra: 03/12/2026. Đã triển khai vào source hiện tại, không cài một gói development skill rồi coi đó là nâng cấp runtime.

**Kết quả:** 536 unittest đạt; kiểm thử Blender 5.3.0 thực tế; 10 mô tả tự nhiên đi qua planner → geometry → render → vision. Ban đầu vision chặn 5/10 ca. Sau sửa cục bộ tối đa hai lượt, 9/10 ca không còn lỗi chặn trong ảnh mẫu. Xe đạp còn lỗi tay quay/bàn đạp, được giữ trạng thái lỗi. Đây không phải chứng nhận mọi video hoặc mọi khung hình đều đúng.

## Nguyên nhân trong pipeline cũ

- Pipeline prepared có giai đoạn dựng asset riêng, nhưng giai đoạn bố trí chỉ nhận model/empty. Nếu kiểm kê ghép một primitive không đúng chức năng, các bước sau rất khó sửa hình dạng đó. Schema vốn đã có custom mesh, mathematical mesh program và curve; vấn đề không đơn thuần là Blender thiếu khả năng dựng hình.
- Guard giữ assembly kiểm tra tính hợp lệ dữ liệu, chưa phân biệt bộ phận đúng với placeholder sai chức năng. Nó chặn cả thay thân đặc bằng thành rỗng. `reference_assets` bắt buộc có ít nhất một model cũng ngăn trường hợp tự dựng từ thư viện trống.
- Blender prepared chưa duyệt ảnh từng cảnh; luồng direct coi nhận xét ảnh là advisory. Unity dùng chính sách chủ yếu kiểm tra sự hiện diện của vật thể. Render thành công không chứng minh silhouette, tiếp xúc hoặc hành động đúng.
- Auto framing orthographic tính cả mesh nền/môi trường lớn. Nhân vật hoặc cơ cấu chính có thể quá nhỏ dù vẫn nằm trong frustum.
- Binding chứng minh một đối tượng có thay đổi transform, không chứng minh hành động mang đúng ý nghĩa. Model còn có thể đoán sai trục cylinder, đặt thanh theo midpoint mà không xoay trục, hoặc để cốc cạnh tay mà không có grip.
- Kiểm tra bounds không xác nhận vật chứa có lòng rỗng, bề mặt ghế thực tế hay phần bị che khuất. Những dữ liệu đo hình học sẵn có của Unity vẫn được giữ, không thay bằng quy tắc theo chủ đề.

## Nguồn nghiên cứu và tương thích

Đã đọc README, skill và tài liệu chuyên đề; xem mã helper/preview/validation và ví dụ phù hợp. Manifest [research-sources.json](research-sources.json) lưu 56 đường dẫn, hash nội dung và Git **tree** SHA. Không chạy, import, cài đặt hoặc đưa code của các repository này vào ứng dụng. Kiến thức runtime và helper mới được viết riêng.

| Nguồn | License ở snapshot | Phiên bản/dependency và quyết định tích hợp |
|---|---|---|
| [EL4CTEO/blender-skills](https://github.com/EL4CTEO/blender-skills) | MIT | Tài liệu yêu cầu Blender 5.2 LTS+, ghi đã kiểm tra 5.3. Chọn kiến thức data API, evaluated geometry, silhouette trước chi tiết, QA nhiều góc. Script review có numpy và helper nội bộ; không nhập nguyên script. |
| [aminghaseminia/blender-animation-skill](https://github.com/aminghaseminia/blender-animation-skill) | MIT | Skill Blender ghi 3.6+, khuyến nghị 4.x; helper ngoài Blender dùng Python 3.9+. Chọn nhịp hành động, key pose, headless preview và kiểm tra API theo bản cài. Không cài các công cụ Remotion/Manim không cần cho pipeline này. |
| [ahujasid/mcp-for-blender](https://github.com/ahujasid/mcp-for-blender) | Metadata hiện tại GPL-3.0-or-later; repository còn LICENSE-MIT | Bản package 2.4.1, Python ≥3.10, mcp ≥1.26,<2 và httpx ≥0.27. Chỉ nghiên cứu cách lấy actual frames, snapshot timeline, khôi phục trạng thái và giới hạn AST. Không sao chép code GPL, không cài MCP thứ hai. Safe mode của repo tự mô tả là guard, không phải sandbox đầy đủ. |
| [oh-ashen-one/blender-agent-skills](https://github.com/oh-ashen-one/blender-agent-skills) | MIT | Không có một bảo đảm tương thích chung cho mọi workflow. Chọn checkpoint theo giai đoạn, chia sẻ mesh, giữ rig, kiểm tra rig/export và ghi rõ bằng chứng hình ảnh. Không lấy bộ dựng cảnh hoặc quy trình push/publish của repo. |
| [iamducnhat/blender-engineering](https://github.com/iamducnhat/blender-engineering) | MIT | Tài liệu validation ghi Blender 5.2.0 LTS; công cụ repo yêu cầu Python ≥3.10. Chọn part/interface graph, profile/revolve, dimensional evidence và contact interval. Không thêm dependency installer, generator hoặc CAD bên ngoài. |
| [libevm/agent-skills — Blender](https://github.com/libevm/agent-skills/tree/main/skills/blender) | Không tìm thấy license trong snapshot | Đọc để đối chiếu khái niệm bpy/data/context/depsgraph và tài liệu API chính thức; không sao chép/phân phối nội dung hay code. Không có cam kết version cụ thể từ manifest được kiểm tra. |

Máy kiểm thử dùng Blender **5.3.0**, GTX 1050 Ti, Cycles/OptiX. Không nâng cấp Blender hay thêm dependency chạy ứng dụng. Server import không cần bpy; helper mới dùng lazy imports. Không suy rộng kết quả thành đã kiểm tra mọi bản Blender được các repo nêu.

## Runtime Skill Manager

`codex_blender/runtime_skills.py` và `codex_blender/skills/` chứa 12 skill: object design, spatial reasoning, scene composition, environment design, animation principles, character animation, mechanical animation, animation simplification, camera direction, visual storytelling, scientific visualization và visual validation.

Mỗi skill có `SKILL.md`, manifest/version, validation reference. Các tài liệu geometry, không gian và pivot/grip có reference chuyên biệt. Có thể sửa riêng các file này; ứng dụng đọc chúng khi lập context. Script `write_runtime_knowledge.py` chỉ là công cụ bảo trì thủ công, không chạy khi tạo video. Wheel đã được kiểm tra chứa đủ 12 skill và màn hình duyệt ảnh.

Planner JSON hiện có chọn skill theo ý nghĩa toàn bộ brief, gán phase và scene index, ghi lý do và reference cần đọc. Không có bảng tên chủ đề/vật thể để quyết định skill. Một selection được cache theo brief/style/catalog; không tạo classifier request cho mỗi object hoặc khung hình. Một phase không cần skill riêng được phép không chọn, thay vì gây lỗi cho cả tác vụ.

Context tối đa **10.000 ký tự**. Nạp nguyên tài liệu cốt lõi trước reference tùy chọn; tài liệu vượt ngân sách được bỏ nguyên khối và ghi lý do, không cắt ngang quy tắc. Log từng stage/scene có ID, version, hash, tài liệu đã nạp/bị lược và số byte. Checkpoint lịch sử hợp lệ được xét trước; accepted scenes và asset hoàn thành không bị dựng lại chỉ vì thêm skill.

## Geometry, không gian, camera và animation

- Giữ native vertices/faces, curve và bounded numerical AST. AST không có `exec`, `eval`, import, file hoặc network; không chạy Blender Python tùy ý do model sinh ra.
- Thêm `mesh.revolve` với profile radius/Z, segment budget và partial angle có cap. Có thể dựng thành rỗng/cutaway bằng dữ liệu ngắn; không hardcode một đồ vật cụ thể.
- `blender_utilities.py`: revolve/hollow mesh, evaluated world bounds, ray cast xuống **mesh thực tế**, căn local anchors, parent giữ world pose, empty pivot và keyframes theo arc length. Một ray support chỉ xác nhận một điểm; không tuyên bố ổn định cả footprint hay không va chạm.
- `component_repairs` cho phép sửa geometry/material đúng bộ phận được nêu trong missing brief, với trích dẫn nguồn. Parent, root transform, source pivot, rig, liên kết bắt buộc và bộ phận khác vẫn được giữ. Bản sửa vẫn phải qua render/vision.
- Custom mesh/curve giống nhau dùng geometry identity chung, độc lập màu, tên, kích thước và chuyển động của instance.
- `camera.subjects` cho phép fit chủ thể và descendants qua các mốc chuyển động, có recenter, bỏ nền lớn. Danh sách rỗng giữ hành vi cũ. Tính năng tự fit này dành cho orthographic camera tĩnh; perspective/tracking vẫn do planner bố trí và ảnh preview kiểm tra.
- Bone có `attachments` cho empty grip/pivot group. Nhánh cầm prop đi cùng bone, tránh double deformation. Đã kiểm tra bằng Blender và GLB reimport; không biến mọi hành động thành preset.
- Unity repair bổ sung patch cho đúng placement motion và node track cần sửa. Geometry/rig/voice/timing và cảnh đạt giữ nguyên. Geometry lỗi ngoài phạm vi patch không được che bằng một kết quả duyệt giả.

## Visual feedback và kiểm soát xuất video

Asset mới render 3/4, ngang và góc cao để nhìn được lòng vật chứa/cấu trúc phía trên. Blender prepared/direct render start/middle/end cùng các action beats; Unity dùng các khung thực tế và pose telemetry hiện có. Ảnh được truyền bằng `-i` tới model hỗ trợ vision. Lỗi chức năng chính nằm trong `issues` và chặn xuất; góp ý thẩm mỹ và điều chưa xác định nằm trong `warnings`.

`visual_validation.py` lưu hash ảnh, task và quyết định pending/failed/approved. Preview không đổi được dùng lại khi tiếp tục. Nếu vision không hoạt động, giữ **pending**, kèm ảnh; không biến thành pass hoặc chỉ kiểm tra exit code. Asset repair nhận lại chính ảnh lỗi. Scene repair chỉ dựng lại cảnh bị chặn, với ngân sách theo cấu hình.

Unity lưu provenance riêng cho từng cảnh trong `unity-layout-context.json` (revision 2): nội dung hành động/yêu cầu, thời lượng cục bộ, cấu hình ảnh, hash bố cục và hash các assembly thực sự được dùng. Prompt signature không đủ để xác nhận tương thích với kịch bản. Cảnh mới và cảnh tiếp tục dùng cùng bộ kiểm tra; thêm/đổi thứ tự cảnh được ghép theo nội dung đã lưu, còn thư viện tăng thêm asset không liên quan không làm mất bố cục hợp lệ. Chỉ cảnh đã kiểm tra hoặc sửa thành công được đánh dấu tương thích trong checkpoint từng phần. `unity-layout-validation.json` ghi đầy đủ các cảnh lỗi trước khi gọi planner. `prepared_placements` lưu ID yêu cầu theo từng instance, giữ đúng danh tính khi nhiều nhóm dùng chung GLB. Quyết định duyệt và continuation cũng gắn với nội dung kịch bản; ảnh không đổi không tự cho phép dùng approval của yêu cầu khác. Metadata cũ được đối chiếu với scene của preview đã lưu khi có bằng chứng tương ứng.

Trang **Kết quả AI kiểm tra ảnh** chỉ hiển thị kết quả và ảnh thực tế. Người dùng không cần duyệt thủ công. AI dùng planner có vision để kiểm tra, tự sửa cảnh lỗi và kiểm tra lại; lỗi dịch vụ được tự thử lại từ checkpoint với ngân sách hữu hạn, khôi phục sau khi mở lại Studio và tôn trọng tạm dừng/xóa dự án. Khi chưa nhận được kết quả AI, bằng chứng vẫn ở trạng thái pending, không được biến thành approval. Các quyết định `reviewer=human` có từ trước vẫn giữ nguyên nguồn gốc; API quyết định cũ được giữ để tương thích, giao diện tự động không gọi API đó. Unity giữ approval cũ cùng nguồn policy; approval cũ không được mô tả là vừa kiểm tra theo policy mới.

Giữ narration đo theo thời lượng thật, voice mode đã chọn, nhạc, karaoke captions và pause/resume. Mặc định mới là **720×1280, 30 FPS**; giá trị đã lưu/tùy chọn rõ ràng vẫn được giữ.

## Kết quả kiểm thử thực tế

1. **536 unittest, 0 lỗi/0 failure**; log tại `studio-data/validation/final-unit-results.json`.
2. Validator procedural chạy với thư viện tạm: **0 errors, 11 warnings**, kiểm tra 35 primitive API, shared instances, blueprint, rig action, camera, lighting và registry. Không rebuild hoặc xóa library người dùng.
3. Controlled fixtures: 10 chủ đề, ảnh baseline cố ý lấy cả nền rộng và ảnh sau fit chủ thể; chạy Blender thật trong **49,39 giây**. Đây là dữ liệu kiểm thử có chủ đích, không giả làm output lịch sử của ứng dụng.
4. Probe lòng bình: ray gặp đáy tại Z≈0,1 m thay vì miệng/bounds ở Z=2 m. Asset worker thật cũng xuất thành công một vật chứa rỗng từ catalog trống, kiểm tra GLB/recipe và đủ ba preview; chỉ ghi vào thư mục validation riêng. Probe bone grip: offset prop ổn định ở các mốc đã kiểm tra, hierarchy còn sau GLB reimport; thêm pivot vẫn giữ bone parent và world pose. Chưa xác nhận toàn bộ chuyển động sau export.
5. Live planner: 10 brief tự nhiên, không truyền model từ registry; tất cả geometry được planner tạo bằng native JSON. Mỗi ca render start/middle/end và góc chẩn đoán. Vision ban đầu chặn nhà sàn, giếng, tàu ngầm, xe đạp và grip. Chỉ 5 ca này được sửa; lượt hai chỉ còn xe đạp.

| Ca live planner | Kết quả ảnh mẫu sau tối đa 2 lượt sửa |
|---|---|
| Nhà sàn, cầu gỗ, giếng, nhà mái dốc, tàu ngầm | Không còn lỗi chặn; còn cảnh báo về độ rõ các bộ phận/rope |
| Xe đạp | **BLOCKED** — tay quay/bàn đạp chưa đọc được; góc chẩn đoán còn crop |
| Kho lương thực, khu vườn | Không còn lỗi chặn; kết nối thang của kho còn cần quan sát kỹ |
| Nhân vật cầm prop | Không còn lỗi chặn theo vision; grip còn bị che một phần, chưa chứng minh tiếp xúc liên tục |
| Xây dựng từng phần | Không còn lỗi chặn; cần kiểm tra playback giữa các ảnh mẫu |

Ảnh AI thật trước/sau, giữ cả ca chưa đạt:

![Nhóm kiểm thử 1](../../studio-data/validation/runtime-planner-v1/live-comparison-1.jpg)

![Nhóm kiểm thử 2, xe đạp vẫn bị chặn](../../studio-data/validation/runtime-planner-v1/live-comparison-2.jpg)

JSON chi tiết: `studio-data/validation/runtime-planner-v1/vision-review.json`, `vision-review-repair-1.json`, `vision-review-repair-2.json`. Recipe và ảnh mọi lượt sửa được giữ trong từng thư mục ca.

## Thời gian, token và giới hạn

Lượt đo live bao gồm quá trình phát triển/sửa lỗi selector: **15 call, 537,06 giây AI**, 252.119 input token được báo cáo (44.544 cached input), 24.214 output token. Đây là số liệu CLI thực tế, không phải ước lượng chi phí tiền. Lượt batch dựng 10 ca mất 197,68 giây; vision batch đầu 16,45 giây. Selection thành công ban đầu mất 16,13 giây; khi cache khớp không gọi lại. Các lần selector lỗi do phase/context trong quá trình phát triển cũng được tính, không loại để làm đẹp số liệu; các lỗi đó đã được sửa và thêm regression test.

Không có benchmark A/B cùng video trên bản cũ để tuyên bố tỷ lệ tăng tốc. Duyệt ảnh/sửa hình làm tăng chi phí so với chỉ xuất JSON. Bù lại dùng context nhỏ, preview cache, chỉ sửa cảnh lỗi, timeout vision và giới hạn số lượt để tránh chạy vô hạn. Toàn bộ 642 KB source nghiên cứu không được nhét vào mỗi request.

Đây là nâng cấp suy luận có công cụ đo và cổng kiểm tra, không phải bảo đảm hiểu đúng mọi vật thể. Chưa có solver quan hệ vật lý tổng quát, continuous collision detection, contact IK đầy đủ hoặc cơ chế chạy bpy tùy ý trong sandbox hệ điều hành. Bộ test live hiện vẫn có một ca bị chặn; hệ thống giữ lỗi và preview thay vì xuất video chưa đạt.

## File chính và sử dụng

Các module chính: `runtime_skills.py`, `skills/`, `blender_utilities.py`, `visual_validation.py`, `manual_visual_review.py`; tích hợp trong `director.py`, `asset_generation.py`, `asset_recovery.py`, `inventory_planning.py`, `prepare_asset_worker.py`, `models.py`, `render_scene.py`, `camera_framing.py`, `rigging.py`, `planning.py`, `component_reuse.py`, `unity_quality.py`, `bake_unity_assets.py`. Web thêm trang duyệt ảnh và API. `config.py` theo dõi cả thay đổi tài liệu runtime; `pyproject.toml` đóng gói các file skill.

Script kiểm chứng: `validate_blender_intelligence.py`, `validate_runtime_planner.py`, `validate_bone_grip.py`, `build_validation_sheet.py`, `build_live_validation_sheet.py`. Dùng thư mục output mới cho controlled fixture để giữ bằng chứng cũ. Script live có checkpoint, giữ ca đạt và giới hạn hai lượt sửa.

Mở lại Studio để tiến trình server nạp source mới khi các tác vụ hiện tại đã kết thúc. Không cần cài thêm skill, dependency hoặc nâng cấp Blender. Dự án và thư viện hiện có được giữ lại.
