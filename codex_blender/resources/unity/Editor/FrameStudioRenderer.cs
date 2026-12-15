using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;
using UnityEngine.SceneManagement;

namespace FrameStudio.Editor
{
    // Only validated JSON data is consumed. No source evaluation, generated
    // scripts, shell execution, or changes to the user's original scene.
    [InitializeOnLoad]
    public static class FrameStudioRenderer
    {
        const string Scenes = "Assets/FrameStudio/Scenes";
        static string Project => Directory.GetParent(Application.dataPath).FullName;
        static string Inbox => Path.Combine(Project, "FrameStudioJobs");
        static readonly HashSet<string> seen = new HashSet<string>();
        static JObject request, packet;
        static string output, token;
        static int frame, currentShot = -1, reviewIndex;
        static Scene scene, previousScene;
        static FrameStudioTimeline timeline;
        static RenderTexture texture;
        static Action restoreShadows;
        static Texture2D pixels;
        static readonly List<Tuple<int, float, string>> reviews = new List<Tuple<int, float, string>>();
        static double nextPoll, started;
        static bool busy;
        static bool warmup;
        public static bool IsRendering => request != null;

        static FrameStudioRenderer()
        {
            EditorApplication.update += Tick;
            AssemblyReloadEvents.beforeAssemblyReload += () => Finish(false);
        }

        static bool Inside(string path, string root)
        {
            return Path.GetFullPath(path).StartsWith(Path.GetFullPath(root).TrimEnd(Path.DirectorySeparatorChar)
                + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase);
        }

        static void Tick()
        {
            if (busy || EditorApplication.isCompiling || EditorApplication.isUpdating || EditorApplication.isPlaying) return;
            busy = true;
            try
            {
                if (request == null)
                {
                    if (EditorApplication.timeSinceStartup < nextPoll) return;
                    nextPoll = EditorApplication.timeSinceStartup + .5;
                    if (!Directory.Exists(Inbox)) return;
                    foreach (var path in Directory.GetFiles(Inbox, "request.json", SearchOption.AllDirectories).OrderBy(p => p))
                    {
                        JObject candidate;
                        try { candidate = JObject.Parse(File.ReadAllText(path)); } catch { continue; }
                        var candidateToken = (string)candidate["token"];
                        if (string.IsNullOrEmpty(candidateToken) || seen.Contains(candidateToken)) continue;
                        seen.Add(candidateToken);
                        // Retained inbox entries can outlive deleted/temporary output folders.
                        // Skip them without interrupting an active project's preview recovery.
                        string candidateOutput = (string)candidate["output_directory"];
                        if (string.IsNullOrEmpty(candidateOutput)
                            || !File.Exists(Path.Combine(candidateOutput, "unity-scene.json"))) continue;
                        if (File.Exists(Path.Combine(candidateOutput, ".cancelled"))) continue;
                        string statusFile = Path.Combine(candidateOutput, "unity-status.json");
                        if (File.Exists(statusFile))
                        {
                            try
                            {
                                var prior = JObject.Parse(File.ReadAllText(statusFile));
                                if ((string)prior["token"] == candidateToken
                                    && new[] { "completed", "failed", "cancelled" }.Contains((string)prior["state"])) continue;
                            }
                            catch (IOException) { continue; }
                            catch (JsonException) { continue; }
                        }
                        Begin(candidate);
                        break;
                    }
                }
                if (request != null) Step();
            }
            catch (Exception exception)
            {
                Debug.LogException(exception);
                try { if (output != null && Directory.Exists(output)) Status("failed", exception.ToString()); }
                finally { Finish(); }
            }
            finally { busy = false; }
        }

        static void Begin(JObject value)
        {
            // Files may have been synchronized while the Editor was unfocused.
            // Complete asset import before trying to load any model prefabs.
            AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
            var config = JObject.Parse(File.ReadAllText(Path.Combine(Project, "FrameStudioJobs/bridge-config.json")));
            string destination = Path.GetFullPath((string)value["output_directory"]);
            if (!Inside(destination, (string)config["output_root"])) throw new InvalidOperationException("Output outside configured Frame Studio directory");
            if (!Regex.IsMatch(Path.GetFileName(destination), "^[0-9a-f]{32}$")) throw new InvalidOperationException("Invalid Frame Studio job ID");
            output = destination;
            token = (string)value["token"];
            var statusPath = Path.Combine(output, "unity-status.json");
            if (File.Exists(statusPath))
            {
                try
                {
                    var prior = JObject.Parse(File.ReadAllText(statusPath));
                    if ((string)prior["token"] == token && new[] { "completed", "failed", "cancelled" }.Contains((string)prior["state"])) { output = null; return; }
                }
                catch (JsonException) { }
            }
            packet = JObject.Parse(File.ReadAllText(Path.Combine(output, "unity-scene.json")));
            request = value;
            previousScene = SceneManager.GetActiveScene();
            FrameStudioLook.EnsureRenderer();
            restoreShadows = FrameStudioLook.EnableShadows((UniversalRenderPipelineAsset)GraphicsSettings.currentRenderPipeline);
            currentShot = -1; frame = 0; reviewIndex = 0;
            warmup = true;
            started = EditorApplication.timeSinceStartup;
            Application.runInBackground = true;
            int width = (int)packet["width"], height = (int)packet["height"];
            texture = new RenderTexture(width, height, 24, RenderTextureFormat.ARGB32, RenderTextureReadWrite.sRGB);
            texture.antiAliasing = 4;
            texture.Create();
            pixels = new Texture2D(width, height, TextureFormat.RGB24, false);
            Directory.CreateDirectory(Path.Combine(output, "frames"));
            Directory.CreateDirectory(Path.Combine(output, "review"));
            reviews.Clear();
            for (int i = 0; i < ((JArray)packet["shots"]).Count; i++)
            {
                float duration = (float)packet["shots"][i]["duration"];
                foreach (float fraction in new[] { 0f, .25f, .5f, .75f, .99f })
                    reviews.Add(Tuple.Create(i, duration * fraction,
                        Path.Combine(output, "review", $"shot_{i + 1:00}_{fraction:0.00}.png")));
                // Directed shots also sample their action/contact moments (planned in Python).
                if (packet["shots"][i]["review_times"] is JArray actionTimes)
                    foreach (var token in actionTimes)
                    {
                        float at = Mathf.Clamp((float)token, 0, duration * .99f);
                        float fraction = duration > 0 ? at / duration : 0;
                        reviews.Add(Tuple.Create(i, at,
                            Path.Combine(output, "review", $"shot_{i + 1:00}_{fraction:0.000}.png")));
                    }
            }
            Status("rendering");
            Debug.Log("Frame Studio Unity render started: " + output);
        }

        static bool CompletePng(string path)
        {
            if (!File.Exists(path)) return false;
            try
            {
                using (var stream = File.Open(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
                {
                    if (stream.Length < 32 || stream.ReadByte() != 137 || stream.ReadByte() != 80) return false;
                    stream.Seek(-8, SeekOrigin.End);
                    return stream.ReadByte() == 73 && stream.ReadByte() == 69 && stream.ReadByte() == 78 && stream.ReadByte() == 68;
                }
            }
            catch (IOException) { return false; }
        }

        static void Step()
        {
            if (File.Exists(Path.Combine(output, ".cancelled"))) { Status("cancelled"); Finish(); return; }
            var paused = Path.Combine(output, ".paused");
            if (File.Exists(Path.Combine(output, ".pause-requested")))
            {
                if (!File.Exists(paused)) File.WriteAllText(paused, "Unity render paused");
                return;
            }
            if (File.Exists(paused)) File.Delete(paused);
            if ((string)request["mode"] == "preview")
            {
                if (reviewIndex >= reviews.Count) { Status("completed"); Finish(); return; }
                var item = reviews[reviewIndex];
                BuildShot(item.Item1);
                if (!CompletePng(item.Item3)) Capture(item.Item2, item.Item3);
                if (reviewIndex == 0) File.Copy(item.Item3, Path.Combine(output, "preview.png"), true);
                reviewIndex++;
                Status("rendering");
                return;
            }
            int total = (int)packet["frames_total"];
            while (frame < total && CompletePng(Path.Combine(output, "frames", $"frame_{frame + 1:0000}.png"))) frame++;
            if (frame >= total)
            {
                if (!CompletePng(Path.Combine(output, "preview.png")))
                    File.Copy(Path.Combine(output, "frames/frame_0001.png"), Path.Combine(output, "preview.png"), true);
                Status("completed"); Finish(); return;
            }
            var shots = (JArray)packet["shots"];
            int shotIndex = 0;
            for (int i = 0; i < shots.Count; i++)
                if ((int)shots[i]["start_frame"] <= frame) shotIndex = i;
            BuildShot(shotIndex);
            float at = (frame - (int)shots[shotIndex]["start_frame"]) / (float)packet["fps"];
            Capture(at, Path.Combine(output, "frames", $"frame_{frame + 1:0000}.png"));
            if (frame == 0) File.Copy(Path.Combine(output, "frames/frame_0001.png"), Path.Combine(output, "preview.png"), true);
            frame++;
            if (frame % 10 == 0) Status("rendering");
        }

        static Transform Find(Transform root, string name, string rig = null)
        {
            if (!string.IsNullOrEmpty(rig))
            {
                root = root.GetComponentsInChildren<Transform>(true).FirstOrDefault(t => t.name == rig);
                if (!root) throw new InvalidOperationException("Missing armature: " + rig);
            }
            var candidates = root.GetComponentsInChildren<Transform>(true).Where(t => t.name == name).ToList();
            var target = string.IsNullOrEmpty(rig)
                ? candidates.FirstOrDefault(t => t.GetComponentsInChildren<Renderer>(true).Length > 0) ?? candidates.FirstOrDefault()
                : candidates.FirstOrDefault();
            if (!target) throw new InvalidOperationException("Missing asset node: " + name + " / " + rig + " available: " + string.Join(", ", root.GetComponentsInChildren<Transform>(true).Select(t => t.name)));
            return target;
        }

        static FrameStudioTimeline.Binding Binding(Transform target, JObject data, bool delta)
        {
            return new FrameStudioTimeline.Binding { target = target, dataJson = data.ToString(Formatting.None),
                delta = delta, restPosition = target.localPosition, restRotation = target.localRotation,
                restScale = target.localScale };
        }

        static void RestoreAuthoredNames(Transform root, JObject metadata)
        {
            if (!(metadata?["node_aliases"] is JObject aliases)) return;
            // Snapshot before renaming: a logical name may equal another node's
            // exported name. Never guess .001/.002 suffixes or rename a mesh child.
            var transforms = root.GetComponentsInChildren<Transform>(true);
            var targets = new List<(Transform target, string name)>();
            foreach (var alias in aliases.Properties())
            {
                // A bone and its mesh wrapper may legitimately share a name.
                // Identity entries need no mutation; Find keeps its rig scope.
                if (alias.Name == (string)alias.Value) continue;
                var candidates = transforms.Where(t => t.name == (string)alias.Value).ToList();
                var visible = candidates.Where(t => t.GetComponentsInChildren<Renderer>(true).Length > 0).ToList();
                var target = candidates.Count == 1 ? candidates[0] : visible.Count == 1 ? visible[0] : null;
                if (!target) throw new InvalidOperationException("Missing or ambiguous exported node: " + alias.Name + " -> " + alias.Value);
                targets.Add((target, alias.Name));
            }
            foreach (var item in targets) item.target.name = item.name;
        }

        static void CloseShot()
        {
            if (timeline)
                foreach (var player in timeline.clipPlayers) if (player) player.Release();
            if (scene.IsValid()) EditorSceneManager.CloseScene(scene, true);
        }

        static void BuildShot(int index)
        {
            if (currentShot == index) return;
            CloseShot();
            scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Additive);
            // Other open scenes (including a preview interrupted by reload) must not
            // contribute geometry or lights to this shot. Preserve the user's scenes.
            ulong sceneMask = EditorSceneManager.CalculateAvailableSceneCullingMask();
            if (sceneMask == 0) throw new InvalidOperationException("No isolated scene culling mask available");
            EditorSceneManager.SetSceneCullingMask(scene, sceneMask);
            SceneManager.SetActiveScene(scene);
            currentShot = index;
            var shot = (JObject)packet["shots"][index];
            var root = new GameObject("Frame Studio — " + (string)shot["title"]);
            timeline = root.AddComponent<FrameStudioTimeline>();
            timeline.duration = (float)shot["duration"];
            timeline.cameraJson = shot["camera"].ToString(Formatting.None);
            var objects = new Dictionary<string, Transform>();
            var importedRoots = new Dictionary<string, Transform>();
            foreach (JObject item in shot["objects"])
            {
                string name = (string)item["name"];
                var wrapper = new GameObject(name).transform;
                wrapper.SetParent(root.transform, false);
                objects[name] = wrapper;
                string kind = (string)item["kind"];
                if (kind == "model")
                {
                    string asset = (string)item["unity_asset"];
                    if (!asset.StartsWith("Assets/FrameStudio/Library/", StringComparison.Ordinal)) throw new InvalidOperationException("Model outside Unity asset library");
                    var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(asset);
                    if (!prefab) throw new InvalidOperationException("Unity model has not imported: " + asset);
                    var instance = (GameObject)PrefabUtility.InstantiatePrefab(prefab, scene);
                    // Unity renames the main imported object to the filename.
                    if (item["import_root_name"]?.Type == JTokenType.String)
                        instance.name = (string)item["import_root_name"];
                    instance.transform.SetParent(wrapper, false);
                    importedRoots[name] = instance.transform;
                    foreach (var animator in instance.GetComponentsInChildren<Animator>(true)) animator.enabled = false;
                    foreach (var animation in instance.GetComponentsInChildren<Animation>(true)) animation.enabled = false;
                    foreach (var skin in instance.GetComponentsInChildren<SkinnedMeshRenderer>(true))
                    {
                        skin.updateWhenOffscreen = true;
                        skin.forceMatrixRecalculationPerRender = true;
                    }
                    var metadata = item["assembly_metadata"] as JObject;
                    RestoreAuthoredNames(instance.transform, metadata);
                    if (metadata?["node_defaults"] is JObject defaults)
                        foreach (var property in defaults.Properties())
                        {
                            var target = Find(instance.transform, property.Name);
                            var data = (JObject)property.Value.DeepClone();
                            data["location"] = new JArray(0, 0, 0); data["rotation"] = new JArray(0, 0, 0);
                            data["scale"] = new JArray(1, 1, 1); data["keyframes"] = new JArray();
                            timeline.bindings.Add(Binding(target, data, true));
                        }
                }
                else if (kind == "text")
                {
                    var text = wrapper.gameObject.AddComponent<TextMesh>();
                    text.text = (string)item["text"]; text.anchor = TextAnchor.MiddleCenter;
                    text.alignment = TextAlignment.Center; text.fontSize = 100; text.characterSize = .08f;
                    text.color = FrameStudioTimeline.ColorValue((string)item["color"]);
                    if (packet["font"]?.Type == JTokenType.String)
                    {
                        text.font = AssetDatabase.LoadAssetAtPath<Font>("Assets/FrameStudio/Library/" + (string)packet["font"]);
                        if (text.font) wrapper.GetComponent<MeshRenderer>().sharedMaterial = text.font.material;
                    }
                }
                else if (kind != "empty") throw new InvalidOperationException("Bake geometry into a Blender asset first: " + kind);
                timeline.bindings.Add(Binding(wrapper, item, false));
            }
            foreach (JObject item in shot["objects"])
                if (item["parent"]?.Type == JTokenType.String)
                    objects[(string)item["name"]].SetParent(objects[(string)item["parent"]], false);
            var tracked = new HashSet<Transform>();
            foreach (JObject track in (JArray)shot["node_tracks"] ?? new JArray())
            {
                string objectName = (string)track["object"], node = (string)track["node"], rig = (string)track["rig"];
                // Node names belong to the imported assembly, never its placement wrapper.
                // Both may share a name; binding the wrapper would overwrite root animation.
                var target = Find(importedRoots[objectName], node, rig);
                tracked.Add(target);
                var binding = timeline.bindings.FirstOrDefault(b => b.target == target && b.delta);
                if (binding == null)
                {
                    binding = Binding(target, new JObject { ["location"] = new JArray(0, 0, 0),
                        ["rotation"] = new JArray(0, 0, 0), ["scale"] = new JArray(1, 1, 1),
                        ["visible"] = target.gameObject.activeSelf, ["opacity"] = 1 }, true);
                    timeline.bindings.Add(binding);
                }
                var data = JObject.Parse(binding.dataJson); data["keyframes"] = track["keyframes"].DeepClone();
                binding.dataJson = data.ToString(Formatting.None);
                var item = shot["objects"].First(o => (string)o["name"] == objectName);
                var axes = item["assembly_metadata"]?["bone_axes"]?[rig + "/" + node] as JArray;
                if (!string.IsNullOrEmpty(rig))
                {
                    if (axes == null) throw new InvalidOperationException("No calibrated axes for joint " + rig + "/" + node);
                    binding.calibrated = true;
                    binding.axisX = FrameStudioTimeline.Vector(axes[0], Vector3.right);
                    binding.axisY = FrameStudioTimeline.Vector(axes[1], Vector3.up);
                    binding.axisZ = FrameStudioTimeline.Vector(axes[2], Vector3.forward);
                }
            }
            var clipPlayers = new Dictionary<string, FrameStudioClipPlayer>();
            foreach (JObject use in (JArray)shot["animation_clips"] ?? new JArray())
            {
                string owner=(string)use["object"], path=(string)use["asset_path"], rig=(string)use["rig"];
                if (path==null || !path.StartsWith(FrameStudioMixamoImporter.Root,StringComparison.Ordinal))
                    throw new InvalidOperationException("Animation outside the imported Mixamo library");
                var clip=AssetDatabase.LoadAllAssetsAtPath(path).OfType<AnimationClip>()
                    .FirstOrDefault(c=>c.name==(string)use["clip_name"]);
                if (!clipPlayers.TryGetValue(owner,out var player))
                {
                    // Rigid mesh wrappers may have the same names as the bones.
                    // Build the avatar on the declared armature only.
                    var actor=string.IsNullOrEmpty(rig) ? importedRoots[owner] : Find(importedRoots[owner],rig);
                    player=actor.gameObject.AddComponent<FrameStudioClipPlayer>();
                    var mapping=new Dictionary<string,Transform>();
                    if (use["humanoid_bones"] is JObject declared)
                        foreach (var pair in declared.Properties()) mapping[pair.Name]=Find(importedRoots[owner],(string)pair.Value,rig);
                    // Some armatures have an independent neck mesh joint beside the head.
                    if (mapping.TryGetValue("Neck",out var neck) && !mapping["Head"].IsChildOf(neck))
                        mapping.Remove("Neck");
                    var metadata = shot["objects"].First(o => (string)o["name"]==owner)["assembly_metadata"];
                    foreach (var role in new[]{"LeftFoot","RightFoot"})
                        if (mapping.TryGetValue(role,out var foot) && metadata?["spatial"]?[foot.name]?["bounds"] is JArray bounds)
                            player.RegisterSole(importedRoots[owner],mapping["Hips"],foot,
                                FrameStudioTimeline.Position(FrameStudioTimeline.Vector(bounds[0],Vector3.zero)),
                                FrameStudioTimeline.Position(FrameStudioTimeline.Vector(bounds[1],Vector3.zero)));
                    player.Initialize(actor,mapping);clipPlayers[owner]=player;
                    player.PreserveTracks(tracked);
                    timeline.clipPlayers.Add(player);
                }
                Transform prop=null, hand=null;
                Vector3 handle=Vector3.zero, palm=Vector3.zero;
                if (use["grip"] is JObject grip)
                {
                    prop=objects[(string)grip["prop"]];
                    string bone=(string)use["humanoid_bones"][(string)grip["hand"]];
                    hand=Find(importedRoots[owner],bone,rig);
                    var geometry=shot["objects"].First(o => (string)o["name"]==owner)["assembly_metadata"]["rig_geometry"][rig][bone];
                    var center=(FrameStudioTimeline.Vector(geometry["head"],Vector3.zero)
                               +FrameStudioTimeline.Vector(geometry["tail"],Vector3.zero))*.5f;
                    palm=hand.InverseTransformPoint(importedRoots[owner].TransformPoint(FrameStudioTimeline.Position(center)));
                    handle=FrameStudioTimeline.Position(FrameStudioTimeline.Vector(grip["handle"],Vector3.zero));
                }
                player.Add(clip,(float)use["start"],(float)use["end"],(float?)use["offset"]??0,
                    (float?)use["speed"]??1,(bool?)use["loop"]??true,(bool?)use["ground_feet"]??true,
                    prop,hand,handle,palm,(float?)use["blend_in"]??-1,(float?)use["travel_speed"]??0);
            }
            foreach (JObject reach in (JArray)shot["reaches"] ?? new JArray())
            {
                string owner=(string)reach["object"], targetName=(string)reach["target"], node=(string)reach["node"];
                if (!clipPlayers.TryGetValue(owner,out var player) || !objects.TryGetValue(targetName,out var target))
                    throw new InvalidOperationException("Reach needs an actor playing a Humanoid clip and a scene target");
                // The point is target-local like grip handles; a named node carries it when the node moves.
                var world=target.TransformPoint(FrameStudioTimeline.Position(FrameStudioTimeline.Vector(reach["point"],Vector3.zero)));
                var carrier=string.IsNullOrEmpty(node) ? target : Find(importedRoots[targetName],node);
                player.AddReach((string)reach["hand"],carrier,carrier.InverseTransformPoint(world),(float)reach["start"],
                    (float)reach["contact"],(float)reach["release"],(float)reach["end"],(float?)reach["lean"]??.04f);
            }
            var cameraObject = new GameObject("Frame Studio Camera"); cameraObject.transform.SetParent(root.transform, false);
            var camera = cameraObject.AddComponent<Camera>();
            camera.enabled = false; camera.scene = scene;
            camera.overrideSceneCullingMask = sceneMask;
            camera.aspect = (float)packet["width"] / (float)packet["height"];
            camera.nearClipPlane = .05f; camera.farClipPlane = 2000;
            timeline.sceneCamera = camera;
            timeline.Sample(0);
            string directory = Scenes + "/" + Path.GetFileName(output);
            // The sky material needs a folder registered with the AssetDatabase immediately.
            if (!AssetDatabase.IsValidFolder(Scenes))
                AssetDatabase.CreateFolder("Assets/FrameStudio", "Scenes");
            if (!AssetDatabase.IsValidFolder(directory))
                AssetDatabase.CreateFolder(Scenes, Path.GetFileName(output));
            string scenePath = directory + $"/Shot_{index + 1:00}.unity";
            FrameStudioLook.Apply(camera, FrameStudioTimeline.ColorValue((string)shot["background"]),
                                  (float?)shot["ambient"] ?? .5f, scenePath);
            var lights = shot["lights"] as JArray ?? new JArray();
            if (lights.Count == 0) lights = new JArray(new JObject());
            int lightIndex = 0;
            foreach (JObject item in lights)
            {
                var lightObject = new GameObject("Frame Studio Light " + lightIndex);
                lightObject.transform.SetParent(root.transform, false);
                var position = FrameStudioTimeline.Position(FrameStudioTimeline.Vector(item["location"], Vector3.zero));
                if (lightIndex == 0 && (position.sqrMagnitude < .0001f || Mathf.Abs(position.normalized.y) > .98f
                    || Vector3.Dot(position.normalized, -camera.transform.forward) > .98f))
                {
                    var right = Vector3.ProjectOnPlane(camera.transform.right, Vector3.up).normalized;
                    position = 7 * Vector3.up - 5 * right - 4 * Vector3.Cross(right, Vector3.up);
                }
                lightObject.transform.position = position;
                var light = lightObject.AddComponent<Light>();
                light.type = lightIndex == 0 ? LightType.Directional : LightType.Point;
                if (lightIndex == 0)
                {
                    lightObject.transform.LookAt(Vector3.zero);
                    RenderSettings.sun = light;
                    light.shadowStrength = .78f;
                    light.shadowBias = .035f;
                    light.shadowNormalBias = .25f;
                    light.GetUniversalAdditionalLightData().usePipelineSettings = false;
                }
                light.color = FrameStudioTimeline.ColorValue((string)item["color"] ?? "#fff1dd");
                light.intensity = Mathf.Clamp(((float?)item["energy"] ?? 1500) / 1200, .05f, 8);
                light.range = 60;
                light.shadows = lightIndex == 0 ? LightShadows.Soft : LightShadows.None;
                lightIndex++;
            }
            EditorSceneManager.SaveScene(scene, scenePath);
            File.WriteAllText(Path.Combine(output, $"unity-shot-{index + 1:00}.json"),
                new JObject { ["scene_path"] = scenePath, ["title"] = shot["title"],
                    ["instances"] = objects.Count, ["node_tracks"] = ((JArray)shot["node_tracks"] ?? new JArray()).Count }.ToString());
        }

        static void Capture(float at, string path)
        {
            timeline.Sample(at);
            // URP's SingleCameraRequest skips the camera volume update and can
            // inherit a stale Editor grading stack. Render this base camera normally.
            var renderRequest = new RenderPipeline.StandardRequest { destination = texture };
            if (!RenderPipeline.SupportsRenderRequest(timeline.sceneCamera, renderRequest))
                throw new InvalidOperationException("The active Unity render pipeline does not support URP camera rendering");
            // Initialize URP material state before reading the first skinned frame.
            if (warmup && timeline.clipPlayers.Count > 0)
            {
                RenderPipeline.SubmitRenderRequest(timeline.sceneCamera, renderRequest);
                warmup = false;
            }
            RenderPipeline.SubmitRenderRequest(timeline.sceneCamera, renderRequest);
            if ((string)request["mode"] == "preview")
            {
                var measurements = new JArray();
                foreach (var binding in timeline.bindings.Where(b => !b.delta))
                {
                    var renderers = binding.target.GetComponentsInChildren<Renderer>().Where(r => r.enabled).ToArray();
                    if (renderers.Length == 0) continue;
                    var bounds = renderers[0].bounds;
                    foreach (var renderer in renderers.Skip(1)) bounds.Encapsulate(renderer.bounds);
                    var points = new List<Vector3>();
                    foreach (int x in new[] { -1, 1 }) foreach (int y in new[] { -1, 1 }) foreach (int z in new[] { -1, 1 })
                        points.Add(timeline.sceneCamera.WorldToViewportPoint(bounds.center + Vector3.Scale(bounds.extents, new Vector3(x,y,z))));
                    measurements.Add(new JObject { ["name"] = binding.target.name,
                        ["screen_rect"] = new JArray(points.Min(p => p.x), points.Min(p => p.y), points.Max(p => p.x), points.Max(p => p.y)),
                        ["nearest_depth"] = points.Min(p => p.z),
                        ["position"] = new JArray(binding.target.position.x, binding.target.position.y, binding.target.position.z) });
                }
                File.WriteAllText(path + ".pose.json", new JObject {
                    ["time"] = at, ["measurement_coordinates"] = "Unity world; screen rect viewport 0..1; bounding overlap is advisory",
                    ["objects"] = measurements,
                    ["joints"] = new JArray(timeline.bindings.Where(b => b.calibrated).Select(b => b.target)
                        .Concat(timeline.clipPlayers.SelectMany(p => p.MappedBones)).Distinct().Select(t =>
                        new JObject { ["name"] = t.name,
                            ["position"] = new JArray(t.position.x,t.position.y,t.position.z),
                            ["rotation"] = new JArray(t.localRotation.x,t.localRotation.y,t.localRotation.z,t.localRotation.w) }))
                }.ToString(Formatting.None));
            }
            var old = RenderTexture.active;
            try
            {
                RenderTexture.active = texture;
                pixels.ReadPixels(new Rect(0, 0, texture.width, texture.height), 0, 0, false);
                pixels.Apply(false);
                byte[] png = pixels.EncodeToPNG();
                string temporary = path + ".partial";
                File.WriteAllBytes(temporary, png);
                if (File.Exists(path)) File.Delete(path); // Only an incomplete generated frame is replaced.
                File.Move(temporary, path);
            }
            finally { RenderTexture.active = old; }
        }

        static void Status(string state, string error = null)
        {
            if (output == null) return;
            File.WriteAllText(Path.Combine(output, "unity-status.json"), new JObject {
                ["state"] = state, ["token"] = token, ["frames_rendered"] = frame,
                ["reviews_rendered"] = reviewIndex, ["shot"] = currentShot + 1,
                ["error"] = error, ["elapsed_seconds"] = EditorApplication.timeSinceStartup - started,
                ["heartbeat_unix_ms"] = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() }.ToString());
        }

        static void Finish(bool refresh = true)
        {
            restoreShadows?.Invoke();
            restoreShadows = null;
            CloseShot();
            if (previousScene.IsValid() && previousScene.isLoaded) SceneManager.SetActiveScene(previousScene);
            if (texture) { texture.Release(); UnityEngine.Object.DestroyImmediate(texture); }
            if (pixels) UnityEngine.Object.DestroyImmediate(pixels);
            request = null; packet = null; output = null; texture = null; pixels = null; timeline = null;
            scene = default(Scene); previousScene = default(Scene);
            currentShot = -1;
            if (refresh) AssetDatabase.Refresh();
        }
    }
}
