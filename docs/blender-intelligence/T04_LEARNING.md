# Học từ t04 và tối ưu pipeline video

Đối chiếu ngày 09/12/2026 với project local
`C:\Users\thanh\Documents\t04_template3dvideo`. Thay đổi áp dụng vào
`codex-blender`; không sửa scene, clip, setting hay source model của project mẫu.

## Kỹ thuật đã chọn

| Mã/tài liệu đã đọc trong t04 | Bài học | Áp dụng hiện tại |
|---|---|---|
| `Assets/TuLanh/Scripts/SetMotion.cs` | Sample theo thời gian/cue, easing có chủ đích, camera có điểm focus rõ | Planner trả cue/pose gọn; local compiler tạo chuyển tiếp mềm khi được yêu cầu; hướng dẫn camera theo hành động |
| `Assets/TuLanh/Scripts/GirlActions.cs` | Blend pose, giữ chân, giới hạn reach/wrist và kiểm tra tay xuyên thân khi blend | Runtime knowledge yêu cầu tiếp xúc theo rig thực, kiểm tra cả chuyển tiếp; chỉ tái sử dụng clip khi catalog xác nhận tương thích |
| `Assets/BanTau/Scripts/BanTauSetMotion.cs` | Tách diễn xuất theo cue và dùng mốc lời đọc cho nhịp hành động | Giữ thời gian shot-local và binding; ưu tiên anticipation → contact/peak → hold → recovery |
| `Assets/TuLanh/Scripts/ShadowFit.cs` | Bóng phải phủ vùng focus trong suốt dolly | Hướng dẫn chẩn đoán camera/shadow theo shot, không thay toàn bộ lighting khi một cảnh lỗi |
| `Production/ban-tau-vu-tru/tools/make_audio.py` | Cache lời đọc, đo audio/word timing, không ép thoại vào thời lượng ước lượng | Giữ audio cache và thoại nguyên văn; không gửi danh sách audio sinh tạm vào dàn ý |
| `Production/rules/VIDEO_STANDARD.md` | Lưu phiên bản, xem contact/peak và chuyển tiếp, chỉ sửa phần lỗi | Giữ checkpoint kịch bản khi sửa hình học; checkpoint layout vẫn kiểm tra asset/rig thực và từng shot |

Đây là chuyển giao kỹ thuật chung, không ép tên nhân vật, kích thước cơ thể,
walk speed, số cảnh, ending hoặc template của t04 lên video khác. Không nhập
nguyên bộ C# hay clip sang rig khác. Các hướng dẫn được viết ngắn trong runtime
skills có version/hash, chọn qua planner hiện có và giới hạn context hiện có.

## Thay đổi chạy trong ứng dụng

1. **Dàn ý chỉ nhận tài nguyên liên quan.** `story_context.support_assets` bỏ
   font đã được tool giải quyết, cue/TTS cache và audio sinh tạm. Giữ audio upload,
   lựa chọn rõ ràng và cache được gọi tên chính xác. Không xóa hay tạo lại audio.
   Dàn ý không có trường chọn giọng nên không nhận cả voice catalog; bước viết
   scene vẫn có các giọng hợp lệ để xử lý nhiều người nói.
2. **Danh tính kịch bản tách khỏi mesh.** Cache dựa trên brief, reference hash,
   yêu cầu ở mức câu chuyện (ID, nhãn, source, role, số lượng, có rig) và constraints.
   Thêm connector hoặc thay đường dẫn model không buộc viết lại thoại/actions.
   Compile lại bằng asset path hiện tại; hợp đồng layout riêng vẫn phát hiện thay
   đổi hình học. Thay nội dung, số lượng hoặc yêu cầu thật sự tạo cache khác.
   Chỉ nhận checkpoint cũ khi xác minh đúng legacy key; giữ nguyên file cũ.
3. **JSON chuyển động theo kênh.** `unity_motion_channels` dùng
   `[time,x,y,z]` cho transform, `[time,value]` cho opacity/visibility, rồi đổi
   thành `UnityLayout`/`Keyframe` cũ trước validation và lưu checkpoint. Giữ mọi
   camera, rig/node, binding, label và số vòng quay. Full checkpoint hợp lệ được
   đọc trước cơ chế mới, không dựng lại cảnh đã xong.
4. **Inbetween do tool tính.** `easing="smooth"` tạo chuyển tiếp quintic có giới
   hạn 100 key/track, giữ chính xác cue và endpoint. `linear` giữ tốc độ đều cho
   cơ cấu/quay/flow. Kênh có thời gian riêng, visibility vẫn là bước bật/tắt.
   Không scale phần cứng từ zero; reject dữ liệu không hữu hạn, giờ trùng/đảo,
   opacity sai miền, scale không dương và track vượt ngân sách.

Compiler chỉ xử lý JSON đã validate, không thực thi code do model sinh ra.
Renderer và định dạng scene cuối không đổi. Blender vẫn làm/cache asset; Unity
dựng, animate và render. QA hình ảnh, pause/resume và ngân sách sửa từng shot giữ
nguyên; không dùng nén JSON để bỏ validation hay duyệt hình.

## Đo trên dữ liệu thực đã lưu

Project `d4e4f533473a41e2b568511cf73455d7` (video chiếc ô, 7 cảnh):

| Dữ liệu JSON UTF-8 | Trước | Sau | Giảm |
|---|---:|---:|---:|
| Task lập dàn ý, giữ toàn bộ prompt và speech catalog | 224.045 byte | 38.910 byte | **82,63%** |
| Bố cục/chuyển động 7 cảnh | 90.405 byte | 56.868 byte | **37,10%** |

Danh sách support assets giảm từ 1.517 xuống 16 mục. Linear replay khôi phục
**đúng toàn bộ 7 layout**, bao gồm sparse keys, pose, camera và binding. Một lượt
chuyển đổi local đo khoảng 15 ms; đây không phải số đo tốc độ inference.

Usage lịch sử: **43 lượt**, 1.923.566 input token, 169.088 cached input token,
87.955 output token, 2.499,549 giây AI cộng dồn; 3 lượt thiếu usage. Log có retry,
restart và sửa cảnh nên không phải baseline A/B sạch. Không cộng cached token
thêm lần nữa vào input, không suy ra chi phí hoặc tỷ lệ giảm token từ byte.

Chưa chạy A/B mới với model. Chuyển tiếp smooth mới được kiểm tra bằng unittest;
replay số đo trên dùng linear để kiểm tra không mất dữ liệu. Những Unity frame
đã có không chứng nhận chất lượng của mọi chuyển động mới hoặc chứng minh toàn
bộ animation không va chạm.

Chạy lại benchmark offline, không gọi AI/Unity và không sửa project gốc:

```powershell
.\.venv\Scripts\python.exe scripts/benchmark_t04_learning.py --project d4e4f533473a41e2b568511cf73455d7 --reference-project C:\Users\thanh\Documents\t04_template3dvideo
```

Report máy đọc và hash các file nguồn:
[t04-learning-benchmark.json](../../studio-data/t04-learning-benchmark.json).

## Kiểm tra

Regression bao gồm: giữ câu chuyện qua sửa geometry, rebind model path hiện tại,
đổi yêu cầu thật sự phải đổi cache, nhận legacy checkpoint đúng danh tính,
không mất audio đã chọn/upload, roundtrip motion, giữ contact cue và multi-turn,
schema CLI nhận tọa độ âm, giới hạn key và full checkpoint ưu tiên trước nén.
Đã chạy **217 unittest**, tất cả đạt, gồm các suite Unity, screenplay, planner,
runtime skills, prepared layout, inventory và asset preparation. `git diff --check`
không có lỗi whitespace. Năm scene được bảo vệ trong t04 vẫn giữ nguyên hash.

Mở lại bằng `start-studio.cmd` để launcher nạp source mới. Setting và renderer
đã lưu của mỗi project vẫn có hiệu lực.
