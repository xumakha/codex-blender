# Codex ↔ Blender

Công cụ MCP chạy trên máy để Codex biến prompt và nội dung bạn cung cấp thành cảnh Blender, ảnh xem trước và video MP4. Không cần OpenAI API key riêng: Codex đang kết nối là phần hiểu yêu cầu; Blender là phần dựng và render.

Luồng hoạt động: **prompt/nội dung trong Codex → mô tả cảnh JSON → Blender → PNG + .blend + MP4**.

Render ưu tiên GPU cho cả Cycles và khử nhiễu. Khi GPU hỗ trợ, dùng OpenImageDenoise trên GPU; các GPU NVIDIA cũ như GTX 1050 Ti dùng khử nhiễu OptiX. Thiết lập được áp dụng lại khi mở job đã lưu để tiếp tục render, giữ nguyên các khung hình hoàn chỉnh. MP4 ưu tiên H.264 NVENC sau khi FFmpeg thử mã hóa thành công trên phần cứng thật; nếu không có NVENC thì dùng libx264 và ghi rõ trong log. Có thể chọn `CODEX_BLENDER_DEVICE=CPU` hoặc `CODEX_BLENDER_VIDEO_ENCODER=CPU` để ép chạy CPU, hoặc `CODEX_BLENDER_VIDEO_ENCODER=NVENC` để bắt buộc NVENC. Animation, đọc/ghi ảnh, âm thanh và bộ lọc phụ đề vẫn cần CPU. Kiểm tra thực tế bằng `.\.venv\Scripts\python.exe scripts/qa_gpu_pipeline.py --job JOB_ID` (xuất mẫu riêng, không đổi job).

## Giao diện tạo video — Frame Studio

### Unity, Mixamo và texture Gemini tùy chọn

Unity MCP kết nối project đã cấu hình; bộ runtime có thêm `unity-scene-authoring` và
`unity-humanoid-animation`. Skill Codex đi cùng repo tại
[.agents/skills/unity-frame-studio/SKILL.md](.agents/skills/unity-frame-studio/SKILL.md).

Trong **Cài đặt → Mixamo**, nhập FBX đã tải từ tài khoản Mixamo của bạn. Unity tạo và
kiểm tra Humanoid Avatar, xuất catalog clip, rồi planner có thể chọn clip theo hành động
khi bật **Ưu tiên clip Mixamo/Humanoid** trong **Chế độ tạo Assets**. Rig procedural cần
mapping rõ ràng từ vai trò Humanoid tới xương thật. Clip được lấy mẫu theo thời gian tuyệt
đối bằng Playables, giữ chuyển động root trong placement; xương do clip điều khiển không
được nhận node track trùng. Khi chưa có clip phù hợp, dùng chuyển động đã có.

Để nhập cả thư mục FBX có sẵn, chạy lệnh sau từ thư mục dự án với môi trường Python
của Studio. Thay đường dẫn bằng thư mục nguồn. Lệnh bỏ qua các file trùng nội dung,
giữ nguyên bản gốc và đồng bộ một lần. Mở Unity liên kết để cập nhật catalog.

```powershell
python -c "from codex_blender.mixamo import import_directory; print(import_directory(r'..\t04_template3dvideo\Assets\TuLanh\Animations\Mixamo'))"
```

Planner nhận clip Humanoid theo từng cảnh có rig phù hợp. Với rig chuẩn của thư viện,
chọn tên rig và để `humanoid_bones={}` để compiler điền mapping. `ground_feet` bám theo
biên đế giày đã xuất, có thể tắt cho động tác trên không. Khi xách đồ bằng một tay,
`grip` chỉ định tên đạo cụ, tay và điểm cầm trong hệ tọa độ cục bộ của đạo cụ.
Kết quả kiểm tra tại `studio-data/mixamo-reviews/` lưu các ID clip cần loại theo vị trí
khớp của từng rig. Danh sách này chỉ lọc lựa chọn tự động, giữ nguyên FBX và cảnh đã lưu.

Trong **Cài đặt → Nano Banana 3**, có công tắc dịch vụ Gemini, lưu/xóa key, kiểm tra kết nối,
kiểu texture `photogrammetry`/`splats` và đầu ra 1K/2K/4K/8K. Chọn thêm **Hỗ trợ texture + UV**
cho dự án cần dùng. Đây là tạo texture trên mesh hiện có: Blender tạo UV và atlas màu gốc,
Gemini tạo atlas chi tiết, rồi Blender ghép texture vào bản GLB/BLEND và component recipe mới,
giữ nguyên rig, trục xương và nguồn cũ. Từ khóa không thay thế một khâu tái dựng hình học 3D.
Đầu ra 8K có bước nâng độ phân giải của model; metadata ghi kích thước ảnh thực nhận.

**Gemini không phải phụ thuộc bắt buộc.** Tắt công tắc, thiếu key, hết quota, lỗi mạng hoặc
lỗi bước UV/texture đều quay về asset/vật liệu gốc và tiếp tục luồng dựng thông thường.
Key nằm trong `studio-data/gemini-credentials.json` đã được Git bỏ qua, tách biệt với key
ElevenLabs; không đưa vào project JSON hay phản hồi giao diện. Không commit key vào repo.

Kiểm tra: `python -m unittest tests.test_gemini tests.test_mixamo`; kiểm tra Blender thật
bằng `python scripts/qa_optional_textures.py` (fixture offline) hoặc thêm `--live` để yêu cầu
một texture Gemini 1K. `scripts/qa_optional_integrations_browser.py` dùng API giả lập để
kiểm tra giao diện. `scripts/qa_unity_humanoid.cs` là method body cho Unity MCP execute_code,
dùng asset mẫu Timeline trong scene QA riêng để kiểm tra retargeting, seek và nhiều frame thật.

Thư viện có thể tự đồng bộ sang một project Unity đã cài `com.unity.cloud.gltfast`.
Chạy một lần để chọn project đích:

```powershell
.\.venv\Scripts\python.exe -m codex_blender.unity_sync configure --project C:\Users\thanh\Documents\FrameStudioUnity
.\.venv\Scripts\python.exe -m codex_blender.unity_sync sync
```

Khi mở Studio hoặc Blender MCP, một worker nền kiểm tra thư viện mỗi 5 giây và
chép asset mới/đã đổi vào `Assets/FrameStudio/Library`. GLB giữ mesh, vật liệu,
hierarchy và rig có sẵn; recipe lắp ghép, ảnh, audio, font và word timings đi kèm
được chép nguyên. Unity nhận model qua glTFast khi Asset Database refresh; đồng bộ
file không cần Unity đang mở. File `.blend` gốc ở lại thư viện Blender. Worker
không xóa asset Unity, không đổi `.meta` GUID, và giữ nguyên bản Unity đã sửa riêng
(ghi xung đột vào `studio-data/unity-sync-status.json`). Đổi thư mục thư viện cần
chạy lại `configure`. Đặt `enabled: false` trong `studio-data/unity-sync.json` để tắt.
Xem trạng thái bằng `python -m codex_blender.unity_sync status`; có thể chạy riêng
worker bằng `python -m codex_blender.unity_sync watch` mà không khởi động lại render.

Nhạc/âm lượng, lựa chọn voice, tỷ lệ khung hình, độ phân giải, FPS, samples và các lựa chọn tạo asset được tự lưu khi người dùng thay đổi. Mặc định video nằm trong `studio-data/preferences.json`, độc lập với từng dự án; kết quả AI và việc mở dự án cũ không ghi đè mặc định này. Trình duyệt giữ các thay đổi chưa đồng bộ để khôi phục nếu đóng trang ngay hoặc máy chủ cũ đang bận; lần kết nối máy chủ mới tiếp theo sẽ đồng bộ. Dự án mới dùng các lựa chọn đã lưu.

Tên dự án tự lấy chủ đề ngắn từ kịch bản, viết HOA, tách biệt với tiêu đề đầy đủ trong video. Ví dụ dự án **CẦU TREO** xuất file **cau-treo.mp4**: bỏ dấu tiếng Việt, viết thường, nối các từ bằng dấu gạch ngang. Cả nút tải ở Studio và lịch sử render dùng tên này. Thư mục job giữ thêm đường dẫn `video.mp4` để tiếp tục render và tương thích với dự án cũ; thay tên dự án không làm mất checkpoint hoặc khung hình đã render. JSON local có thể khai báo `scene.project_name` riêng, giữ tiêu đề đầy đủ trong `scene.title`.

### Tạo asset từ ảnh

Tab **Tạo asset từ ảnh** nhận 1–4 ảnh PNG/JPG của cùng một đối tượng, tên asset, mô tả bổ sung và phong cách. Codex phân tích ảnh thật; Blender dựng mô hình bằng hình học 3D, render preview rồi xuất GLB tĩnh có vật liệu vào thư viện. Có thể tải GLB/file Blender hoặc bấm **Dùng trong dự án** để ưu tiên mô hình trong video hiện tại.

Chọn **Nhiều asset từ một ảnh** nếu ảnh chứa nhiều đồ vật. Chọn tối đa 5/10/20/40 món, nhập tên bộ assets và thêm đúng một ảnh. Có thể ghi tên các món cần lấy trong phần chi tiết hoặc để trống để tự nhận diện. Các góc nhìn trùng của cùng đồ vật được gộp lại; mỗi món có GLB, preview và file Blender riêng. Tiến trình và lỗi hiển thị theo từng món; những món thành công vẫn được giữ trong thư viện khi món khác lỗi.

Đây là bản diễn giải hình dáng/màu sắc từ ảnh, phù hợp với vật thể có cấu trúc rõ; không phải quét 3D hay bảo đảm tái tạo chính xác các mặt khuất. Các ảnh đầu vào được gửi tới Codex khi bấm dựng. Tác vụ và log được lưu trên máy, có thể theo dõi sau khi tải lại trang; tác vụ bị ngắt khi server khởi động lại có thể lấy lại đầu vào để thử lại.

Trong luồng video dùng assets chuẩn bị sẵn, khi các lượt sửa không làm asset cũ phù hợp, chế độ tự sửa sẽ chuyển sang dựng bản thay thế cho các component của riêng asset đó. Tool giữ file nguồn, rig/pivot và các asset đã hoàn thành; bản thay thế phải qua kiểm tra geometry và preview trước khi dùng. Bản xuất bị chặn do nhầm phép chuyển mesh sang GLB được kiểm tra lại từ thiết kế đã lưu, không dựng lại từ đầu. Số lượt dựng thay thế được lưu cùng checkpoint để tải lại hoặc tiếp tục không tạo vòng lặp vô hạn.

Kiểm tra luồng Blender/GLB bằng `python scripts/smoke_assetgen.py`. Thêm `--live` để thử Codex với ảnh tổng hợp do bài test tự render. `python scripts/qa_assetgen_browser.py` kiểm tra giao diện trên server test cổng 8766 bằng Chrome và Playwright.

Chạy `start-studio.cmd` (nhấp đúp trên Windows), rồi mở **http://127.0.0.1:8765**. Hoặc chạy:

```powershell
.\.venv\Scripts\python.exe -m codex_blender.cli studio
```

Ứng dụng chạy trên máy, không cần đưa lên dịch vụ hosting. `start-studio.cmd` tự khởi động server nền và mở trình duyệt; chạy lại sẽ dùng server đã có. Nếu chạy lệnh CLI trực tiếp thì giữ cửa sổ Terminal mở khi sử dụng. Codex CLI phải được đăng nhập (`codex.cmd login status`). Log và PID của server nền ở `studio-data/server.log` và `studio-data/server.pid`.

Đăng nhập hoặc đổi tài khoản ngay tại **Cài đặt → Tài khoản Codex → Đổi tài khoản Codex**. Studio mở trang đăng nhập chính thức của OpenAI và tự cập nhật khi hoàn tất; liên kết **Mở trang đăng nhập OpenAI** dùng khi trình duyệt không tự mở. Chọn tài khoản mới trên trang OpenAI; nếu trang vẫn nhận tài khoản cũ, đăng xuất tài khoản đó trên trang OpenAI rồi dùng lại liên kết. Phiên này dùng chung với Codex CLI trên máy. Nếu tác vụ dừng vì hết hạn mức, đăng nhập tài khoản còn hạn mức rồi bấm **Tiếp tục** tại tác vụ để dùng checkpoint đã lưu. Dự án, assets và khung hình đã render được giữ nguyên. Studio không tự đổi tài khoản và không gửi token đăng nhập về giao diện.

Trong Studio:

Tab **Âm thanh** cho phép dùng lời thoại **Theo prompt**, tải **File có sẵn** hoặc nhập lời với **Voice AI**. Hai chế độ thủ công dùng một track giọng đọc bắt đầu từ đầu video. Chọn **Không voice** để chỉ xuất một track nhạc nền xuyên suốt và vẫn giữ lời thoại làm nội dung phụ đề nếu đã bật phụ đề.

Âm lượng nghe thử nhạc, file voice và mẫu TTS cập nhật ngay theo thanh kéo. Voice hỗ trợ tăng tới 200%; 100% là mức của file gốc. Chỉnh volume trong trình phát cũng đồng bộ về thanh kéo và cài đặt đã lưu. Bản mix cuối còn áp dụng giảm nhạc khi có lời đọc và giới hạn đỉnh âm thanh; nghe riêng từng track dùng mức gain đã chọn. Kiểm tra bằng `.\.venv\Scripts\python.exe scripts/qa_preview_volume.py` (audio và API giả lập riêng, không gọi dịch vụ voice hoặc đổi dự án đang dùng).

Mặc định mới: voice 130%, nhạc 3%, bật tự giảm nhạc khi có lời đọc; các lựa chọn người dùng lưu vẫn được ưu tiên. Ducking hạ nhạc nhẹ theo voice, giữ ít nhất 50% biên độ nhạc đã chọn (giảm tối đa khoảng 6 dB riêng ở bước ducking), vào trong 25 ms và hồi dần với release 450 ms. Bộ giới hạn đỉnh của bản mix vẫn hoạt động khi tổng âm thanh quá lớn. Studio giữ chế độ voice đã chọn và dùng một bài nhạc xuyên suốt, ưu tiên đúng file đã chọn trong thư viện. Bản xuất bỏ SFX và planner không thêm VFX trang trí; hoạt cảnh 3D, phụ đề và đồ họa giải thích vẫn được giữ. Khi chỉ sửa audio, `audio.encode_video(..., source_video=..., output=...)` chép nguyên luồng hình và phụ đề đã có, phối lại voice/nhạc vào file mới trước khi thay bản xuất cũ.

Phụ đề tự dùng **Montserrat Black, weight 900** đi kèm tool (giấy phép SIL OFL trong `codex_blender/resources/fonts/`), luôn **VIẾT HOA**, cỡ chữ lớn và cụm tối đa 4 từ. Nền cam bo tròn chỉ xuất hiện trong thời gian của từ đang được đọc, không kéo qua khoảng nghỉ. Không cần chọn hoặc tải font. Nội dung gửi TTS vẫn giữ nguyên cách viết gốc. Tool giữ mốc từ hợp lệ từ Edge/ElevenLabs và điều chỉnh theo tốc độ voice; nếu thiếu mốc hoặc không khớp chữ, tool căn trực tiếp audio với lời phụ đề bằng [Stable Whisper forced alignment](https://github.com/jianfch/stable-ts#alignment), chạy CPU trên máy. Model `base` được tải một lần vào `studio-data/models/caption-alignment`; audio không được gửi lên dịch vụ căn từ. Kết quả căn được lưu riêng, không ghi đè mốc gốc. Đoạn khó căn được thử lại bằng nhận dạng độc lập và khoảng lặng ở hai đầu. Nếu vẫn chưa căn đủ hoặc model căn từ không khả dụng, tool giữ các mốc hợp lệ khi có thể và ước tính phần còn thiếu trong khoảng có tiếng nói của file voice, rồi tiếp tục xuất video từ các khung đã render. Từ ước tính có `timing: estimated`, báo cáo `caption-timing.json` có `estimated: true`; không coi đây là mốc đo chính xác. Cache riêng lưu nguyên nhân và kết quả ước tính để lần tiếp tục không lặp cùng lỗi; đổi audio hoặc lời phụ đề tạo cache mới. `render.log` ghi chi tiết cảnh báo và tên file voice. Phụ đề không có voice cũng dùng mốc ước tính. File voice hỏng hoặc không đọc được vẫn cần sửa trước khi xuất. Nội dung phụ đề cần đúng lời đọc; tiếng nền, phát âm hoặc bản chép lời sai có thể làm giảm độ chính xác. Kiểm tra bằng `scripts/qa_montserrat_captions.py`.

Thư viện mới **Universal Core & Interior** có 180 asset từ hai ảnh tham khảo mới, tại `assets/generated/universal-interior-v1/`. Mỗi món có GLB, BLEND chỉnh sửa được, PNG và metadata; các mesh được đặt tên riêng, gốc giữa đáy. Mở `catalog.html` hoặc tìm `universal-interior-v1` trong Thư viện assets. Bộ khối, cơ khí, nội thất và bảy diorama là các diễn giải 3D theo ảnh, tĩnh và chưa có rig nhân vật. Thư viện cũ vẫn được giữ nguyên.

1. Nhập một **prompt tổng** mô tả nội dung, bối cảnh và hành động, hoặc nhập file `.txt`. Có thể thêm tối đa bốn ảnh để định hướng màu sắc, hình khối, chất liệu và nhận diện nhân vật.
2. Chọn **Chế độ tạo Assets** trong tab Prompt. **Tự động – Hybrid** mặc định chọn cách dựng phù hợp cho từng vật thể. **Full AI Generation** dựng toàn bộ hình học trong Blender. **Library First** ưu tiên model phù hợp rồi tự dựng phần còn thiếu. Bấm **Tạo video** để biên soạn kịch bản trước và dựng từng cảnh theo kịch bản đó.
3. Mô tả lời thoại, giọng đọc, nhạc và hiệu ứng âm thanh trong prompt tổng. Chế độ **Theo prompt** tự lấy lời đọc và các mốc của từng cảnh, tạo giọng tiếng Việt/Anh và phụ đề theo từng đoạn. Để dùng một bản thu hoặc nhập lời riêng cho cả video, chọn **File có sẵn** hoặc **Voice AI** trong tab **Âm thanh**.
4. Tỷ lệ, độ phân giải và FPS trong prompt được ưu tiên; nếu không ghi thì dùng giá trị ở **Xuất video**. Giữ nguyên các mốc phân cảnh/lời thoại đã ghi; suy ra thời lượng khi không có mốc (tối đa 3600 giây). Nhận cả khoảng thời lượng: **90–120 giây** cùng timeline kết thúc **01:35** sẽ tạo video **95 giây**, giữ đủ các phân cảnh. Nếu chỉ có khoảng, AI chọn thời lượng trong khoảng đó. Lời đọc không bị cắt ngầm để ép vào cảnh: nếu không thể đọc kịp, ứng dụng báo rõ đoạn cần chỉnh.
5. Bấm **Tạo video** để biên soạn toàn bộ timeline, dựng bối cảnh và chuyển động của từng cảnh, tạo âm thanh rồi render MP4. Danh sách **Phân cảnh theo prompt** cho xem mốc thời gian, hành động và lời thoại. Mỗi hành động phải gắn với đối tượng có chuyển động; chỉ di chuyển camera không đủ. Nếu prompt hoặc đầu vào dựng đã đổi, bấm xuất/preview sẽ lập kế hoạch mới thay vì dùng lại cảnh cũ.
6. Khi Blender đang render, thanh tiến trình hiển thị **phần trăm và số khung hình**. Bấm **Tạm dừng** để dừng sau khung hình đang xử lý; **Tiếp tục** dựng tiếp và giữ các khung đã xong. Thời gian tạm dừng không tính vào giới hạn thời gian render. Nút này có trong giai đoạn chờ/render, trước bước ghép MP4; bước lập kế hoạch và tạo âm thanh chỉ hiển thị trạng thái xử lý.

Mỗi cảnh được kiểm tra theo các đối tượng, bộ phận và hành động trong kịch bản. Blender dựng preview và đo khung nhìn ở các mốc mẫu, sau đó Codex xem ảnh thật để đánh giá khả năng nhận diện, bố cục và nội dung. Kết quả đánh giá bằng ảnh tĩnh có giới hạn với chuyển động nhanh và che khuất tạm thời. Cảnh đạt yêu cầu được lưu vào checkpoint. Mặc định ứng dụng thử tự sửa tối đa ba lần. **Tiếp tục tạo video đang dở** tải các cảnh đã đạt và tiếp tục từ cảnh còn lỗi. **Tiếp tục render** dùng file Blender đã lưu và giữ các khung PNG hợp lệ.

Studio chốt tỷ lệ, đường bao và điểm xoay trước khi thêm chi tiết. Bố cục và ánh sáng ưu tiên thông tin người xem cần thấy ở từng cảnh. Preview lấy khung đầu, giữa và cuối, và thêm tối đa hai khung ở các mốc hành động ít được thể hiện trong ba khung đó. Nhận xét hình ảnh được lưu dưới dạng lưu ý. Lỗi cấu trúc hoặc chuyển động bắt buộc, lỗi Blender và cảnh có vật thể nhưng camera hoàn toàn không thấy chúng ở các mốc kiểm tra vẫn cần sửa.

Prompt và ảnh tham khảo được gửi tới Codex bằng CLI đã đăng nhập trên máy. Dịch vụ voice online dùng `edge-tts` (Microsoft Edge) hoặc ElevenLabs theo giọng đã chọn, cần Internet. Giọng clone VoiceStudio đã đăng ký dùng bộ tạo giọng và model cài trên máy. Voice/nhạc được ghép trên máy. Ứng dụng có thể tổng hợp nhạc nền đơn giản và hiệu ứng hoạt hình (chuông, bước chân, máy móc, click, quét, gió, thở, pop) theo timeline; dùng file trong thư viện khi cần bản thu cụ thể.

Đã thêm giọng ElevenLabs **`gb30mYs9RQJGV3jqCOM2`** vào **Âm thanh → Giọng đọc ưu tiên**, dùng được cho **Theo prompt**, **Voice AI** và **Nghe thử giọng**. Chọn giọng này để dùng cho người thuyết minh chính; yêu cầu giọng cụ thể trong prompt được ưu tiên. Tích hợp dùng [Text to Speech API](https://elevenlabs.io/docs/api-reference/text-to-speech/convert) với model `eleven_flash_v2_5` có hỗ trợ tiếng Việt ([danh sách model](https://elevenlabs.io/docs/overview/models)). Lời đọc được gửi tới ElevenLabs và sử dụng hạn mức của tài khoản; tài khoản/API key phải có quyền truy cập voice ID này.

Giọng Microsoft Edge tự kết nối lại tối đa 5 lần khi dịch vụ ngắt kết nối hoặc chưa trả âm thanh, với tổng thời gian chờ tối đa 120 giây. Giữ nguyên giọng, lời đọc, tốc độ và mốc từ của phụ đề. Nghe thử cùng nội dung/giọng/tốc độ dùng lại file đã tạo thành công để giảm phụ thuộc kết nối.

Studio gọi **ElevenLabs CLI** cho cả nghe thử, voice video và mốc từ của phụ đề. Cài CLI một lần trong workspace rồi đăng nhập:

```powershell
npm.cmd install --prefix studio-data/tools/elevenlabs @elevenlabs/cli@1.14.2
npx.cmd -y @elevenlabs/cli@latest onboard init
.\start-studio.cmd
```

CLI lưu key trong `.env` đã được Git bỏ qua. Studio đọc key ở phía server và truyền vào môi trường tiến trình CLI, không đưa key vào lệnh, dự án hoặc trình duyệt. Key mới từ CLI thay key cũ trong Cài đặt; nếu lưu key khác trong Cài đặt sau đó thì key vừa lưu được ưu tiên. Có thể đặt `ELEVENLABS_CLI_PATH` để dùng binary ở vị trí khác. Các giọng Microsoft Edge vẫn dùng được khi chưa cấu hình ElevenLabs.

Lỗi `paid_plan_required` nghĩa là gói tài khoản chưa có quyền dùng giọng thư viện qua API/CLI, khác với `quota_exceeded` (hết credits). Chuyển sang CLI không thay đổi quyền của gói tài khoản và không tự chọn giọng khác.

Đăng ký một giọng clone từ file mẫu bằng lệnh `.venv\Scripts\python.exe -m codex_blender.voice_clones --name "Tuấn Anh" --sample "ĐƯỜNG_DẪN_FILE_MẪU.mp3"`. Lệnh dùng ElevenLabs CLI, giữ bản sao mẫu trong `studio-data/voice-samples` và lưu trạng thái trong `studio-data/voice-clones.json`. Chỉ giọng có voice ID thật và không cần xác minh mới được chọn để tạo speech. Nếu tài khoản chưa có quyền Instant Voice Cloning, giọng xuất hiện ở trạng thái **Chưa clone**; chạy lại lệnh khi có quyền phù hợp sẽ cập nhật cùng mục giọng, không thêm mục trùng. Key và file mẫu không được gửi tới Codex.

Giọng **Tuấn Anh** dùng mẫu MP3 người dùng cung cấp, tương ứng giọng nguồn ElevenLabs `gb30mYs9RQJGV3jqCOM2`, để tạo tiếng bằng VoiceStudio local. Chọn **Âm thanh → Giọng đọc ưu tiên → Tuấn Anh**, rồi **Nghe thử giọng**. Mã nguồn VoiceStudio ở `C:\Users\thanh\Documents\voicestudio`; engine trong checkout này là placeholder rỗng. Engine v0.5.8 có kiểm tra SHA-256 và model Q8 được lưu riêng trong `studio-data/tools/voicestudio`, mẫu gốc, WAV và bản chép lời nằm trong `studio-data/voice-samples/tuan-anh`. Không cần mở VoiceStudio hoặc đăng nhập ElevenLabs. Studio gọi binary OmniVoice GGUF bằng Vulkan trên GPU, tạo từng đoạn tuần tự để hạn chế thiếu bộ nhớ. Cấu hình đường dẫn nằm trong mục `local` của `studio-data/voice-clones.json`, không gửi tới trình duyệt; giữ các thư mục này và cập nhật đường dẫn nếu chuyển máy. Mã ElevenLabs chỉ ghi nhận giọng nguồn; độ giống phụ thuộc mẫu thu. Model GGUF hiện tại chỉ dành cho mục đích phi thương mại theo [tài liệu engine VoiceStudio](https://github.com/debpalash/VoiceStudio/blob/v0.5.8/docs/engines/omnivoice-gguf.md). Engine chưa trả mốc từ; tool căn lời phụ đề với audio bằng model cục bộ trước khi ghép video. Kiểm tra thực tế nút nghe thử và giải mã âm thanh bằng `.venv\Scripts\python.exe scripts/qa_local_voice_browser.py` khi Studio đang chạy.

Luồng dựng hỗ trợ nhiều cảnh 3D, nhóm bộ phận có khớp/pivot, transform, xuất hiện/ẩn đối tượng, camera keyframes và ánh sáng riêng từng cảnh. Mô hình GLB tĩnh không tự có rig; AI phải dựng bộ phận tách rời cho động tác cần khớp. Yêu cầu vượt khả năng dựng/âm thanh được báo lỗi thay vì âm thầm bỏ cảnh. Việc kiểm tra timeline và chuyển động không bảo đảm mọi chi tiết hình ảnh được diễn giải chính xác; xem preview trước khi render chất lượng cao.

Trước khi dựng, AI liệt kê các yếu tố hình ảnh từ prompt: bối cảnh, nhân vật, đạo cụ, diện mạo và số lượng bộ phận. Mỗi yếu tố/bộ phận phải gắn với hình khối Blender thật; ảnh tham khảo không được dùng thay mô hình. Công thức `repeat` lặp cả nhóm và các phần con để dựng đủ tầng, bậc thang, cửa sổ, lan can mà không phải rút gọn thành một khối lớn. Các hành động phải tác động đúng nhân vật/đạo cụ được liệt kê. Thời lượng khai báo trong kịch bản được ưu tiên hơn câu yêu cầu thử ngắn còn lưu từ trước. Bản thử ngắn chỉ áp dụng khi prompt không khai báo thời lượng đầy đủ. Kéo dài một cảnh mở đầu không thể thay thế toàn bộ các cảnh trong timeline. Giao diện hiển thị phân cảnh ngay khi biên soạn xong, trong lúc Blender đang được dựng.

### Thư viện dùng lại

- **Cài đặt → Thư mục assets cố định:** chọn bằng hộp thoại hoặc dán đường dẫn tuyệt đối tới thư mục có sẵn. Mặc định là `assets/` của workspace.
- Upload, file TTS tạo thành công, GLB xuất từ Blender và ảnh thumbnail được lưu trong thư mục đó. Tên/mô tả/tags nằm trong file `.asset.json` bên cạnh GLB để AI tìm và chọn lại.
- Asset tự dựng trong bước chuẩn bị video được tự động lưu vào kho ngay khi kiểm tra thành công, kèm GLB, file Blender, preview, recipe và rig. Video sau đọc lại kho hiện tại và ưu tiên dùng asset đã có; cùng yêu cầu, phong cách và ảnh tham khảo sẽ dùng lại kết quả hoàn chỉnh giữa các dự án mà không gọi dựng lại. File bị thiếu hoặc thay đổi sẽ được kiểm tra lại trước khi dùng. Không cần bấm **Lưu asset** cho các asset này.
- Sau khi preview hoặc render hoàn tất, bấm **Lưu asset**; đặt tên, mô tả và chọn các đối tượng cần nhóm. Tool xuất GLB tĩnh, giữ chất liệu, đưa gốc tọa độ về giữa đáy và tạo thumbnail.
- Thư viện cung cấp gợi ý model và recipe để tái sử dụng. Model GLB trong thư mục cấu hình có thể dùng trực tiếp nếu hợp lệ. Khi thiếu model phù hợp, Blender có thể dựng bằng primitive, mesh tùy chỉnh, vật liệu, nhóm pivot và rig. Mục **Tiến độ dựng cảnh** hiển thị các mục dùng model sẵn, các mục tự dựng, cảnh đang xử lý và kết quả sửa.
- Trình dựng mesh nhận đỉnh và mặt hoặc đoạn Python giới hạn để tính chúng. Đoạn mã có thể dùng toán học, biến cục bộ và list comprehension. Trình diễn giải chỉ xử lý dữ liệu hình học, với ngân sách truy cập qua `CODEX_BLENDER_MESH_BUDGET` và `CODEX_BLENDER_OBJECT_BUDGET`. Có thể điều chỉnh timeout qua `CODEX_BLENDER_PREVIEW_TIMEOUT` và `CODEX_BLENDER_RENDER_TIMEOUT` (giây).
- Đã lưu sẵn **Nhà phát minh áo vàng** và **Tòa nhà 10 tầng cắt lớp** từ video mẫu vào `assets/generated/` trong workspace này.
- Đổi thư mục không di chuyển hoặc xóa tài nguyên cũ. Các render đang chạy giữ nguyên thư mục đã chụp lúc bắt đầu; dự án cũ có thể cần chọn lại tài nguyên nếu thư viện đổi.

Dự án được lưu trong `studio-data/projects/`; cài đặt thư viện ở `studio-data/settings.json`; render vẫn nằm trong `outputs/`. Các dữ liệu cục bộ này được bỏ qua bởi Git. Nhấn **Lưu dự án** trước khi đóng để giữ phần chỉnh sửa mới.

Nếu render bị ngắt, bấm **Tiếp tục render** để chạy lại job đã lưu: giữ nguyên cảnh, âm thanh và thư mục assets của job, bỏ qua các khung PNG hoàn chỉnh, dựng lại các khung thiếu hoặc bị ghi dở rồi ghép MP4. **Xem render.log** mở log; lần chạy tiếp được nối vào log cũ. Thay đổi prompt hoặc cấu hình chỉ áp dụng khi tạo một job mới.

Trong **Thư viện assets**, bấm **Xuất assets** để tải toàn bộ thư viện đang chọn thành `studio-assets.zip` (tối đa 2 GB). Trên máy khác, chọn thư mục thư viện rồi bấm **Nhập assets** và chọn gói ZIP đó. Gói giữ model GLB/Blender, preview, âm thanh, font, metadata, registry và recipe lắp ráp. File giống nhau được bỏ qua; nếu trùng đường dẫn nhưng khác nội dung, bộ nhập được lưu thành phiên bản riêng và cập nhật các tham chiếu trong JSON. Assets đang có được giữ nguyên. Đây là đồng bộ thủ công bằng gói ZIP; dự án, lịch sử render và cài đặt máy không nằm trong gói. Kiểm thử bằng `tests/test_asset_transfer.py` và `scripts/qa_asset_transfer.py`.

### Kiểm thử Studio

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
# Cần server tại 8766 và Chrome để chạy kiểm thử trình duyệt:
.\.venv\Scripts\python.exe scripts/qa_studio_browser.py http://127.0.0.1:8766
# Kiểm tra nút tạm dừng và tiến trình trên desktop/mobile bằng API giả lập, cần Chrome:
.\.venv\Scripts\python.exe -m scripts.qa_studio_pause
# Dùng các GLB đã seed để kiểm tra render + mix audio thật:
.\.venv\Scripts\python.exe scripts/smoke_studio_media.py
# Kiểm tra AI thật (gửi một prompt và ảnh mẫu, dùng hạn mức Codex):
.\.venv\Scripts\python.exe scripts/smoke_studio_planner.py
```

Đã kiểm tra 12 bài test, giao diện desktop/mobile bằng Chrome, xuất 2 GLB từ Blender, render dùng lại GLB với âm thanh/phụ đề, và Codex lập cảnh thật với ảnh tham khảo. Kiểm thử âm thanh dùng tín hiệu mẫu để xác nhận đường trộn; chất lượng voice riêng phụ thuộc file bạn cung cấp. Tham khảo [Codex non-interactive mode](https://learn.chatgpt.com/docs/non-interactive-mode) và [edge-tts](https://github.com/rany2/edge-tts).

## Cài đặt trên Windows

Yêu cầu Python 3.11+, Codex có hỗ trợ MCP, Blender 4.2+ (khuyến nghị thử bản bạn đang dùng bằng smoke test). FFmpeg được cung cấp qua thư viện Python.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
```

`requirements.lock` khóa các thư viện đã kiểm thử trên Windows. Có thể cài bằng `pip install -r requirements.lock` rồi `pip install --no-deps -e .`. Nếu pip gặp lỗi `InvalidChunkLength` trong môi trường mạng này, dùng `uv --system-certs pip install --python .venv/Scripts/python.exe -e .` (cần cài uv trước).

Cài Blender từ https://www.blender.org/download/. Tool tự tìm Blender trong PATH và `C:\Program Files\Blender Foundation`. Nếu cài ở nơi khác, đặt biến môi trường trước khi mở Codex:

```powershell
$env:BLENDER_PATH = 'D:\Apps\Blender\blender.exe'
.\.venv\Scripts\python.exe -m codex_blender.cli doctor
```

Hoặc dùng Blender headless qua gói `bpy` trong chính môi trường Python (chỉ khi có wheel phù hợp Python/hệ điều hành):

```powershell
.\.venv\Scripts\python.exe -m pip install bpy
```

## Kết nối Codex

Chạy từ workspace này; lệnh đăng ký server vào cấu hình Codex của tài khoản hiện tại:

```powershell
codex.cmd mcp add blender -- 'C:\Users\thanh\Documents\codex-blender\.venv\Scripts\python.exe' -m codex_blender.server
```

Nếu cần đường dẫn Blender tùy chỉnh, thêm `--env 'BLENDER_PATH=D:\Apps\Blender\blender.exe'` trước `--`. Mở lại phiên Codex để nạp server. Kiểm tra bằng `codex.cmd mcp list`. Có thể gỡ bằng `codex.cmd mcp remove blender`.

Dùng `codex.cmd` trên Windows để tránh lỗi PowerShell chặn file `codex.ps1`. File `scripts/connect-codex.ps1` cũng chứa lệnh đăng ký với đường dẫn tự động.

## Sử dụng bằng prompt

Sau khi kết nối, nhắn Codex:

> Dùng tool blender tạo video 5 giây, tỉ lệ 16:9: khối lập phương xanh xoay trong vòng kim loại vàng, nền studio tối. Tiêu đề ORBIT STUDIO. Render preview, kiểm tra bố cục rồi xuất MP4 và gửi đường dẫn file.

Với nội dung riêng:

1. Chép ảnh, mô hình `.glb`, nhạc/giọng đọc có sẵn và font vào `assets/`.
2. Gửi prompt, nội dung chữ, tên file và yêu cầu về thời lượng, tỉ lệ khung hình cho Codex.
3. Codex gọi `blender_info`, `list_assets`, lập cảnh và gọi `create_video`.
4. Codex kiểm tra preview, xuất video và theo dõi `video_job_status` đến khi hoàn tất.

Ví dụ:

> Dùng blender tạo clip dọc 8 giây, 720×1280 cho sản phẩm trong assets/product.glb, tiêu đề “Sản phẩm mới”, dùng nhạc assets/music.mp3. Trong JSON, asset ghi là product.glb và audio ghi là music.mp3. Dùng font vietnamese.ttf cho chữ tiếng Việt. Camera tiến gần sản phẩm, sản phẩm xoay nhẹ. Xuất MP4.

Đường dẫn trong JSON tính từ thư mục `assets/`, không có tiền tố `assets/`. Đặt font `.ttf`/`.otf` có đủ ký tự tiếng Việt và khai báo trường `font` để hiển thị dấu đúng.

## Những gì bản này dựng được

- Cube, sphere, cylinder, cone, torus, plane; chữ nổi 3D; ảnh đặt trên mặt phẳng; mô hình GLB.
- Màu sắc, chất liệu kim loại, độ nhám, ánh sáng studio và camera di chuyển.
- Keyframe vị trí, góc xoay và tỉ lệ theo giây; một timeline cho mỗi video.
- Rig xương Blender cho nhân vật hình khối: armature, vertex weights cứng và pose keyframes; camera perspective hoặc orthographic.
- Dùng Montserrat Black đi kèm có đủ dấu tiếng Việt; nhạc theo từng đoạn và hiệu ứng chim hót, ruồi vo ve, nước nhỏ giọt được tổng hợp theo phong cách hoạt hình.
- Nếu bật **Lưu assets mới có khả năng tái sử dụng**, Blender thử xuất các vật thể tĩnh độc lập đã đánh dấu thành GLB trong `assets/generated/video-<job_id>/`. Cảnh vẫn render nếu không thể ghi cache. Người dùng có thể lưu thêm model từ video đã render.
- Nhạc hoặc giọng đọc có sẵn; MP4 H.264/AAC, PNG preview và file `.blend` chỉnh sửa tiếp.
- Job nền có trạng thái, tiến độ số frame, log lỗi; khởi động lại MCP không làm mất job đang chạy.

Studio biên soạn prompt thành nhiều shot có geometry, rig và keyframes riêng; renderer thực thi JSON đã được kiểm tra. Chưa sinh footage chân thực, tự gắn xương và skin mềm cho mesh bất kỳ, hoặc điều khiển cửa sổ Blender đang mở. Studio tạo voice riêng; Blender renderer nhận file âm thanh. Render dùng máy cục bộ, thời gian phụ thuộc độ phức tạp và độ phân giải. Mỗi lần sửa/render tạo job mới để giữ lại kết quả trước.

Renderer dùng Cycles, mặc định 16 samples với denoising. Khi tạo preview, render video hoặc tiếp tục render, tool tự chọn GPU tương thích: OptiX/CUDA (NVIDIA), HIP (AMD), oneAPI (Intel), Metal (Apple). Tool kiểm tra yêu cầu driver của Blender; nếu không có GPU phù hợp thì dùng CPU. Lỗi cấp phát bộ nhớ hoặc driver GPU được thử lại bằng CPU, giữ các khung hình đã hoàn tất. Thiết bị và lý do dùng CPU xuất hiện trong `render.log`; việc chọn GPU không đổi độ phân giải, FPS, samples hoặc âm thanh đã lưu.

Kiểm tra thiết bị bằng `.venv\Scripts\python.exe scripts/check_render_device.py`. Có thể đặt biến môi trường `CODEX_BLENDER_DEVICE=CPU` trước khi mở Studio để dùng CPU, hoặc `CUDA`, `OPTIX`, `HIP`, `ONEAPI`, `METAL` để chọn backend; mặc định là `AUTO`. GPU chỉ tăng tốc phần render 3D; thời gian lập kế hoạch AI và tạo giọng nói phụ thuộc dịch vụ tương ứng. Tốc độ thực tế cần đo với cảnh của bạn, đặc biệt trên card ít VRAM.

## Chạy trực tiếp để kiểm tra

```powershell
.\.venv\Scripts\python.exe -m codex_blender.cli render examples/product.json --mode preview
.\.venv\Scripts\python.exe -m codex_blender.cli render examples/product.json --mode video
.\.venv\Scripts\python.exe -m codex_blender.cli status JOB_ID
```

Kết quả ở `outputs/<job_id>/`: `scene.json`, `scene.blend`, `preview.png`, `frames/`, `video.mp4` (video mode), `render.log`, `status.json`. CLI trả về job ID ngay; chỉ trạng thái `completed` mới xác nhận xong. Frame PNG được giữ lại nên video dài có thể tốn nhiều dung lượng.

Các tool MCP: `blender_info`, `list_assets`, `scene_schema`, `create_video`, `video_job_status`, `video_preview`, `video_job_log`.

## Kiểm thử

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe scripts/smoke_render.py
```

Smoke test dựng video thật 1 giây, 320×180 và dùng FFmpeg giải mã để kiểm tra MP4. Không cần tài khoản hoặc gọi mô hình khi chạy các kiểm thử này.

Đã kiểm thử trong workspace này với Python 3.13.7, `bpy==5.3.0`, `mcp==1.30.0`: 5 kiểm thử qua và video smoke được render/giải mã thành công. Smoke test dùng primitives/chữ/camera; khả năng nhập GLB, ảnh, font và âm thanh cần kiểm tra thêm với tài nguyên thực tế của bạn.

## Phạm vi truy cập

Renderer nhận mô tả JSON có kiểm tra kiểu dữ liệu, không chạy đoạn Python từ prompt. Assets phải nằm trong thư mục `assets/`; output được lưu trong `outputs/`. Chỉ dùng GLB tự chứa cho mô hình. File `.blend` đầu ra có thể mở bằng Blender; không nhận `.blend` đầu vào có script. MCP dùng stdio, không mở cổng mạng.

Tài liệu giao thức/cách kết nối: [OpenAI MCP](https://learn.chatgpt.com/docs/extend/mcp?surface=cli). Render nền: [Blender command line](https://docs.blender.org/manual/en/latest/advanced/command_line/render.html).


## Universal procedural assets and restored voice

See [PROCEDURAL_ASSETS.md](PROCEDURAL_ASSETS.md) for the reusable Blender library, registry, generic blueprint/description composition, animation and scene APIs, preview generation and validation commands. Voice controls support prompt narration, TTS and uploaded recordings; narration uses a natural speaking rate, punctuation-aware short pauses and measured audio duration. Shots and animation timelines extend as needed rather than speeding up or cutting speech. New video defaults are 1080x1920 at 30 FPS. Existing user settings and original assets are preserved.

[T04 production learning and measured context/motion reductions](docs/blender-intelligence/T04_LEARNING.md) documents cue-based animation guidance, bounded local easing, geometry-independent story checkpoints and offline replay results. Existing approved layouts remain reusable.

Unity rendering targets the project saved in `studio-data/unity-sync.json`; open that same project in the Editor. Preview uses the local FrameStudioJobs bridge independently of MCP transport. The render worker checks for a different open project before synchronizing or queueing a job, and diagnostics name the configured project. A failed preview can resume with its saved frames.

Edge TTS cần `edge-tts>=7.4.1` để nhận diện kết nối bị đóng trước khi có âm thanh và phát hiện audio bị cắt giữa chừng. Tool giữ giọng đã chọn, thử tối đa 5 kết nối trong thời gian chờ tổng, bỏ bản audio/timestamp dở trước khi thử lại và giữ file thành công trước đó. Không bật thêm vòng retry bên trong thư viện để tránh nhân số yêu cầu. `server.log` ghi loại lỗi và mã đóng kết nối, không ghi lời đọc hay token dịch vụ. Kết nối từng giọng vẫn có thể chập chờn từ phía dịch vụ; cập nhật thư viện không bảo đảm Microsoft luôn trả âm thanh.

### Merged local and GitHub workflows

New and existing drafts default to `generation_workflow=prepared`: search the current library, assemble reusable parts, generate only missing assets, then stage shots with editable recipes and motion pivots. Completed validated assemblies remain reusable when the library grows.

Khi bật **Tự động sửa lỗi assets và phân cảnh**, bước dựng asset tự gửi lỗi Blender và bản thiết kế thất bại về Codex, sửa riêng asset đó rồi xuất/kiểm tra lại; mặc định tối đa 3 lần sửa sau lần dựng đầu tiên. Asset đã hoàn thành được giữ nguyên. Bản thử nằm trong thư mục staging riêng, chỉ được đưa vào thư viện sau khi GLB, recipe, hierarchy, rig, file Blender và preview hợp lệ. Tiến trình tự chạy tiếp nếu sửa thành công. Nếu hết số lần sửa, các asset độc lập còn lại vẫn được chuẩn bị rồi tool báo rõ những asset chưa đạt; không bỏ qua vật thể bắt buộc để xuất video thiếu nội dung. Lỗi thiếu dung lượng, quyền ghi hoặc không chạy được Blender được báo ngay. Checkpoint giữ bản thiết kế, lỗi và số lần thử khi tạm dừng/tiếp tục.

`python scripts/qa_asset_recovery.py` giả lập một lỗi xuất asset và phản hồi Codex, sau đó dùng Blender thật để xuất lại, nạp recipe, render chuyển động của rig và kiểm tra dùng lại asset đã hoàn thành. Kịch bản này dùng thư viện tạm dưới `outputs/`, không gọi Codex thật hoặc sửa assets gốc.

Asset đang làm dở được giữ đồng thời component, rig, liên kết và mô tả `missing`. Tool kiểm tra phần hiện có, tự ghép lại các component bị bỏ sót trong bản sửa và chỉ chuyển phần thiếu sang bước tạo bổ sung. Không coi asset này là hoàn tất để dựng cảnh. Bộ tham chiếu luôn kèm model và recipe đang dùng; cache tạo bổ sung phân biệt cả cấu trúc, pivot, rig và nội dung file nguồn để tránh dùng nhầm kết quả cũ.

Hoàn thiện rig đang thiếu được phép thêm xương và gắn thêm bộ phận mà vẫn giữ xương/pivot cũ. Khi tách mesh từ model nguồn, tool đối chiếu node GLB thực tế và vị trí nghỉ; bộ phận mới có origin khớp đúng nhưng `asset_pivot` sai được tính lại điểm trích xuất, không dời joint. Nếu cần rig đầy đủ hơn, có thể dùng nguyên recipe đã chuẩn bị trong thư viện với cùng nguồn hình học và giữ transform gốc; bản assembly trước đó được lưu lại. Bản sửa tùy ý làm mất mesh, đổi pivot cũ hoặc thay asset đã hoàn tất vẫn bị từ chối. Sau giới hạn thử tìm trong thư viện, mục còn hợp lệ nhưng chưa hoàn tất giữ nguyên `missing`, ghi `repair_fallbacks` và chuyển sang bước tạo phần thiếu thay vì mắc kẹt ở kiểm kê.

Kiểm kê assets lưu riêng từng mục trong `inventory-state.json` của dự án. Khi một mục sai schema, thiếu số lượng hoặc mất file, các mục còn hợp lệ được giữ nguyên; Codex chỉ nhận mục lỗi để trả bản sửa theo token, rồi tool ghép và kiểm tra tại máy. Tên, ID và trích dẫn hợp lệ được giữ ổn định. Rà soát prompt chỉ trả các mục bổ sung hoặc lỗi cụ thể, không viết lại toàn bộ danh sách. Kết quả rà soát hoàn tất cũng được lưu để dùng lại khi tạm dừng/tiếp tục. Bản lưu cũ được kiểm tra từng mục để phục hồi phần còn tốt. Thư viện vẫn được đọc mới mỗi lần chạy; asset hoàn thành giữ nguyên, chỉ những mục chưa có hình mới tìm thêm trong thư viện vừa cập nhật. Lỗi còn lại sau giới hạn tự sửa được báo rõ cùng tiến độ đã giữ; không bỏ qua vật thể bắt buộc.

Lập kịch bản dùng dàn ý ngắn với ID phân đoạn nguồn, ID asset và ID lời đọc; tool lấy lại nội dung gốc tại máy. Lượt viết cảnh nhận tối đa 4 cảnh để giảm số lần gọi AI, nhưng từng cảnh được kiểm tra và lưu riêng trong `screenplay-work/`. Nếu một cảnh sai, chỉ các cảnh chưa đạt được gửi lại; cảnh đã đạt và dàn ý được dùng lại khi tiếp tục. Tool tự điền đường dẫn model, rig, số lượng, giọng đọc mặc định và timeline liên tục; mốc cảnh/lời thoại rõ trong prompt được giữ đúng. Không có mốc thì thời gian ban đầu là ước tính, sau đó được nối dài theo audio thật. Cả quy trình dùng thư viện và Full AI dùng cơ chế này. Kịch bản hoàn chỉnh đã lưu trước đó vẫn được kiểm tra và dùng lại; không xóa assets hoặc frame render. Số cảnh hoàn thành xuất hiện trong tiến độ. Cơ chế giảm dữ liệu lặp và phạm vi sửa lỗi; tốc độ thực tế phụ thuộc nội dung và dịch vụ AI, không cam kết tỷ lệ tăng tốc cố định.

Studio tự chọn model cho **từng lượt lập kế hoạch**. Việc đơn giản ưu tiên `gpt-6-luna`. Đọc ảnh, lắp ráp nhiều phần và chuyển động đơn giản trên rig có sẵn dùng `gpt-6.1-terra`. Rig mới, cơ cấu phức tạp và cảnh cắt lớp bắt đầu với Sol ở mức `medium`.

Khi phải thử lại, Studio nâng dần từ Luna qua Terra, Sol rồi đến `gpt-6.3-astra` nếu catalog Codex CLI có model này. Ví dụ, lần sửa đầu tiên sau khi dựng rig mới thất bại dùng Astra ở mức `medium`. Nếu Astra không khả dụng, Studio vẫn có thể dùng Sol ở mức `high`. Sửa cục bộ bố cục ưu tiên `medium`. Studio kiểm tra khả năng nhận ảnh và mức suy luận được hỗ trợ, giữ checkpoint khi gặp lỗi mạng hoặc hết hạn mức, và chỉ đặt model cho từng lệnh mà không sửa `~/.codex/config.toml`.

Ưu tiên hình dễ nhận diện, đúng chức năng và chuyển động; giảm chi tiết trang trí, vật liệu phức tạp và keyframe thừa. Thumbnail asset mới dùng 256×256, 4 samples. Cảnh chỉ nhận recipe của các asset cần trong cảnh đó, giữ nguyên prompt, lời đọc và các ràng buộc. Những cảnh/asset đã kiểm tra vẫn dùng lại qua checkpoint.

`planning.log` ghi lựa chọn model và lý do; `planner-usage.json` của dự án lưu số token thực tế do `codex exec --json` trả về, thời gian từng lượt và tổng theo model. Giao diện hiển thị model/mức suy luận và số liệu đã ghi nhận; lượt không có số token được đánh dấu thiếu số liệu. Đây là lựa chọn linh hoạt theo tác vụ, chạy Standard để tránh phụ phí tốc độ; không phải Flex processing API (có thể phải chờ lâu hơn). Chưa giả định tỷ lệ tiết kiệm hay tăng tốc cố định: cần so sánh số liệu thực tế trên cùng workload.

`python scripts/qa_planner_routing.py` kiểm tra chọn model trên dữ liệu tạm bằng CLI giả lập; thêm `--live` để gửi hai yêu cầu nhỏ qua tài khoản Codex đang đăng nhập và ghi thời gian/token thật vào `outputs/planner-routing-qa-*/report.json`. Chế độ `--live` sử dụng quota Codex.

The Assets settings also offer `generation_workflow=direct`, retaining GitHub's hybrid shot generation, rendered preview review and repair checkpoints. `full_ai` selects this direct compiler. Both workflows retain voice modes, karaoke captions, pause/resume and existing render frames. Switching workflow invalidates scene planning without deleting the earlier results.

### Video từ ChatGPT JSON, không gọi Codex

Trong **Chế độ tạo Assets → Quy trình**, chọn **JSON local — không gọi Codex**. Nhấn **Sao chép prompt cho ChatGPT** để lấy hướng dẫn, schema và danh sách asset liên quan từ thư viện hiện tại. Gửi cùng kịch bản cho ChatGPT; dán JSON trả về vào ô Prompt tổng rồi nhấn **Tạo video**. File `.json` cũng có thể nhập bằng nút nhập kịch bản. Nút **Nạp mẫu tủ lạnh local** tạo một dự án mới, dùng model tủ lạnh hiện có và chọn Không voice để thử ngay, không sửa dự án đang mở.

Định dạng là `{"format":"local-video-v1","scene":{...}}`. Tool kiểm tra schema, thời gian, hierarchy, đường dẫn, scale và chặn `mesh.program` trước khi xử lý hình học. Khi sai dữ liệu hoặc thiếu model, tool báo lỗi, không chuyển sang Codex. Thư viện được đọc lại mỗi lần kiểm tra. Có thể lắp vật thể chưa có từ các bộ phận, primitive và keyframe khai báo cụ thể; tool không tự hiểu tên hành động hay tạo model chỉ từ tên gọi. File hướng dẫn gốc: `codex_blender/local_video_prompt.txt`.

Giữ các chế độ voice hiện có. Chọn Không voice hoặc file thu sẵn để chạy offline; auto/TTS có thể gọi dịch vụ giọng đọc và có chi phí riêng tùy nhà cung cấp. JSON có thể đưa mốc cảnh ban đầu; khi tạo video, tool đo audio, thêm khoảng nghỉ ngắn theo dấu câu rồi dời timeline và animation theo thời lượng thật. Mẫu tủ lạnh chỉ là video xoay model để kiểm tra pipeline, chưa phải toàn bộ video giáo dục 10 cảnh.

```powershell
.\.venv\Scripts\python.exe -m codex_blender.cli local-video examples/local-fridge.json --mode preview
```

Lệnh này tạo dự án local và job render mới, dùng thiết lập đầu ra đã lưu cho các trường JSON bỏ trống. Có thể theo dõi job trong Studio. Kiểm tra đầy đủ bằng `scripts/qa_local_video.py` (MP4 thật, không gọi AI), `scripts/qa_local_video_ui.py` (giao diện trên dữ liệu tách biệt) và `tests/test_local_video.py`.

### Dựng cảnh và render bằng Unity

Project mới mặc định chọn **Dựng cảnh và render → Unity · dùng asset Blender**, với quy trình
chuẩn bị asset (`prepared`). Mở project Unity đã cấu hình đồng bộ, có URP và glTFast.
Blender chỉ xuất các assembly GLB có rig/pivot từ thư viện; các lần sau dùng lại bản
đã lưu theo nội dung. Codex lập bố cục bằng tên assembly và node, không gửi lại toàn
bộ mesh hay tạo mã để thực thi. Unity dựng scene, chạy chuyển động và xuất PNG;
FFmpeg ghép video, giọng đọc, nhạc và phụ đề theo thiết lập đã lưu.

Trước khi xuất video, tool render năm mốc của mỗi cảnh trong Unity, đo khung hình và
pose rồi dùng Codex kiểm tra ảnh thật. Tiêu chí nhẹ: đúng và có vật thể chính là đạt.
Chỉ chặn khi vật thể chính thiếu hoàn toàn, sai loại hoặc không xuất hiện trong mọi
ảnh mẫu. Bố cục, tỷ lệ, tiếp xúc tay/chân/đạo cụ, tư thế và diễn hoạt chưa hoàn hảo
được ghi chú, không bắt sửa nhiều lượt. Render lỗi hoặc asset hỏng vẫn bị chặn.
Cảnh thiếu/sai vật thể được sửa riêng; cảnh đạt được lưu để dùng lại. Nhận xét cũ
theo tiêu chí khắt khe được phân loại lại một lượt, giữ ảnh và bản báo cáo gốc trong
`unity-quality/`, không dựng lại geometry hay render lại chỉ vì đổi tiêu chí.

Lượt sửa chỉ gửi cảnh lỗi và nhận bản chỉnh camera/vị trí nhỏ; tool giữ nguyên rig,
chuyển động và các cảnh đã duyệt. Mỗi cảnh có checkpoint riêng. Lượt AI kiểm tra/sửa
Unity chờ tối đa 180 giây mặc định, cấu hình qua `CODEX_UNITY_QUALITY_TIMEOUT_SECONDS`;
nếu `CODEX_PLANNER_TIMEOUT_SECONDS` ngắn hơn thì dùng giới hạn ngắn hơn. Timeout vẫn
giữ kết quả đã hoàn thành để tiếp tục, không bỏ qua kiểm tra ảnh thật sau khi sửa.

Mỗi lượt gọi AI mặc định có 180 giây. Riêng bước dựng asset có 420 giây nếu dữ liệu
đầu vào vượt 64.000 byte, sử dụng Sol hoặc Astra, hoặc đang thử lại sau timeout.
`CODEX_PLANNER_TIMEOUT_SECONDS` đặt thời gian chờ cho mọi lượt gọi, kể cả dựng asset.
Giới hạn riêng của từng bước vẫn áp dụng nếu ngắn hơn.

Khi hết giờ, Studio dừng CLI con thuộc đúng lượt gọi đó và giữ JSON hoàn chỉnh nếu có.
Nếu chưa có JSON hợp lệ khi dựng asset mới hoặc bổ sung asset cũ, Studio thử lại
tối đa một lần, ưu tiên model khác và rút gọn tài liệu tham khảo phụ. Các bộ phận
đã có, nguồn được chỉ định và phản hồi sửa lỗi vẫn được giữ. Nếu cả hai lần đều
hết giờ, Studio tiếp tục các asset độc lập rồi báo những mục còn thiếu. Lần tiếp tục
sau dùng lại checkpoint của mục đang dở.
Kiểm kê assets tự đổi model và thử lại tối đa một lần khi chưa nhận JSON hoàn chỉnh.
Riêng `assets-expanded` chia trước các nhóm requirement lớn; nếu timeout, tool tự tách
từng requirement rồi chia nhỏ trang model, giữ nguyên mỗi recipe/rig. Không gửi lại cùng
khối lớn sang model thứ hai trước khi chia. Kết quả từng token/trang và phương án chia
được lưu trong `inventory-state.json`; mở lại tiếp tục phần còn thiếu, kể cả mục chỉ
được xác nhận giữ nguyên. Ngân sách tối đa bốn lần chia do timeout được giữ qua các lần
mở lại với cùng thư viện. Tác vụ không thể chia nhỏ hơn vẫn được thử model khác một lần;
lỗi dịch vụ kéo dài giữ checkpoint và báo lỗi, không coi thư viện đã được tìm xong.
Đầu vào tra cứu dùng tóm tắt cho các mục được giữ, bỏ giá trị mặc định có thể khôi phục
chính xác. `unchanged_tokens` giữ nguyên mục chưa hoàn tất khi trang model không giúp
bổ sung; bản sửa chỉ cần gửi component thay đổi hoặc đường dẫn `recipe_asset`.
Khi ứng viên có assembly sẵn (dù thư viện nhỏ), kiểm kê dùng đường dẫn tham chiếu; tool nạp nguyên component,
rig, pivot và liên kết từ thư viện, tránh yêu cầu AI chép lại assembly đã có.

Chỉ bổ sung metadata không gian cho assembly cũ còn thiếu; không xuất lại GLB đã
hoàn thành. Đổi âm lượng không làm mất kết quả kiểm tra hình ảnh. Đổi camera, pose,
thời gian hoặc nội dung model/font sẽ kiểm tra lại. Dự án Blender đã lưu và lựa
chọn Blender tường minh vẫn được giữ. Bước đọc ảnh/sửa lỗi có sử dụng quota Codex.

MCP có `create_project_video(prompt, ...)` để dùng cùng quy trình đã kiểm tra và
`project_video_status(project_id)` để theo dõi tiến độ, lỗi chất lượng và kết quả.
`create_video` giữ giao diện SceneSpec Blender cũ và cho phép preview Unity; video
Unity đầy đủ đi qua Studio hoặc `create_project_video` để không bỏ qua kiểm tra.

Scene chỉnh sửa được nằm trong `Assets/FrameStudio/Scenes/<job-id>/Shot_NN.unity`.
Chọn đối tượng `Frame Studio` trong scene, chỉnh `Time` hoặc `Play Preview` của
`FrameStudioTimeline` để xem chuyển động. Kết quả có `unity-scene.json` và
`unity-scenes.json`; job Blender cũ vẫn dùng `scene.blend`. Pause/resume giữ frame
đã xuất. Unity Editor phải mở, không ở Play Mode và không có lỗi biên dịch.

Tên node được đối chiếu với GLB trước khi gửi sang Unity. Tool lưu ánh xạ tên recipe
sang tên Blender thực sự xuất để tránh chọn nhầm mesh con khi tên có hậu tố `.001`.
Cache sai ánh xạ được cập nhật metadata từ recipe, không ghi lại geometry. Nếu worker
vẫn gặp lỗi thiếu node hoặc model chưa import, nó sửa metadata và thử lại tối đa hai
lần trên cùng job; số lần thử được lưu trong `unity-recovery.json`, giữ nguyên frame
đã hoàn thành. Lỗi khác hoặc lỗi còn tồn tại sau giới hạn được báo để kiểm tra tiếp.

Khi Codex báo model quá tải (`at capacity`), tool theo dõi log trực tiếp và ngắt
lượt CLI đang chờ để chuyển ngay sang model khả dụng khác, giữ nguyên prompt,
schema và checkpoint. Model vừa lỗi được tạm bỏ qua trong 10 phút; mỗi model chỉ
được thử một lần trong lượt gọi đó. Nếu tất cả model đều bận, tác vụ dừng có lưu
tiến độ. Lỗi usage/quota không làm phát sinh thêm lượt gọi model. Tool không sửa
cấu hình Codex cá nhân; cơ chế này xử lý vòng chờ retry nội bộ của CLI được mô tả
trong [OpenAI Docs](https://developers.openai.com/codex/config-reference/).

HTTP 429 không kèm thông tin quota được thử lại một lần sau 2 giây trên cùng model,
giữ nguyên yêu cầu. Nếu vẫn lỗi, giao diện báo rõ HTTP 429 thay vì chỉ mã thoát 1.
Thông báo hết quota/usage cụ thể dừng ngay; không đổi model để thử vượt hạn mức.

Thử trên một bản sao project đã có kịch bản và asset:

```powershell
.\.venv\Scripts\python.exe scripts/try_unity_project.py --project <project-id> --mode preview
```

Đây là backend thử nghiệm cho asset GLB và rig/bộ phận đã chuẩn bị. Chưa hỗ trợ
dựng geometry trực tiếp hoặc `full_ai` trong Unity. Chất lượng hình ảnh và hiệu quả
token cần đánh giá trên từng video; thời gian render không bao gồm chuẩn bị asset,
lập bố cục hoặc tạo âm thanh.

### Bundled project font

New projects and karaoke captions use the bundled Montserrat Black font by default.
The font and its OFL license are packaged under `codex_blender/resources/fonts/`.
Missing saved fonts automatically fall back to this bundled font, including on a fresh
machine with an empty asset library. Existing valid custom font selections are preserved.
No Windows font installation or network download is required.
