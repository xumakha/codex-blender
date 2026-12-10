using System;
using System.Collections.Generic;
using System.Linq;
using Newtonsoft.Json.Linq;
using UnityEngine;
using UnityEngine.Rendering;

namespace FrameStudio
{
    [ExecuteAlways]
    public sealed class FrameStudioTimeline : MonoBehaviour
    {
        [Serializable]
        public sealed class Binding
        {
            public Transform target;
            public string dataJson;
            public bool delta;
            public bool calibrated;
            public Vector3 axisX = Vector3.right, axisY = Vector3.up, axisZ = Vector3.forward;
            public Vector3 restPosition, restScale;
            public Quaternion restRotation;
            [NonSerialized] public JObject data;
        }

        public List<Binding> bindings = new List<Binding>();
        public List<FrameStudioClipPlayer> clipPlayers = new List<FrameStudioClipPlayer>();
        public Camera sceneCamera;
        [TextArea] public string cameraJson;
        public float duration;
        [Min(0)] public float time;
        public bool playPreview;
        double previousTime;
        JObject cameraData;
        readonly Dictionary<Transform, float> opacities = new Dictionary<Transform, float>();
        readonly Dictionary<Renderer, Material[]> animatedMaterials = new Dictionary<Renderer, Material[]>();

        // Blender Z-up RH -> glTF Y-up RH -> glTFast's X-reflected Unity space.
        public static Vector3 Position(Vector3 value) => new Vector3(-value.x, value.z, -value.y);
        public static Vector3 Scale(Vector3 value) => new Vector3(value.x, value.z, value.y);
        public static Quaternion Rotation(Vector3 degrees)
        {
            var q = Quaternion.AngleAxis(degrees.z, Vector3.forward)
                  * Quaternion.AngleAxis(degrees.y, Vector3.up)
                  * Quaternion.AngleAxis(degrees.x, Vector3.right);
            return new Quaternion(q.x, -q.z, q.y, q.w);
        }

        public static Vector3 Vector(JToken value, Vector3 fallback)
        {
            if (!(value is JArray a) || a.Count != 3) return fallback;
            return new Vector3((float)a[0], (float)a[1], (float)a[2]);
        }

        public static Color ColorValue(string value)
        {
            return ColorUtility.TryParseHtmlString(value, out var c) ? c : Color.white;
        }

        static JToken Value(JObject data, string property, float at)
        {
            JToken previous = data[property];
            if (previous != null && previous.Type == JTokenType.Null) previous = null;
            float previousAt = 0;
            foreach (var key in ((JArray)data["keyframes"] ?? new JArray()).OrderBy(k => (float)k["time"]))
            {
                var value = key[property];
                if (value == null || value.Type == JTokenType.Null) continue;
                float nextAt = (float)key["time"];
                if (nextAt <= at) { previous = value; previousAt = nextAt; continue; }
                if (previous == null) return null;
                if (property == "visible") return previous;
                float factor = Mathf.Clamp01((at - previousAt) / Mathf.Max(.000001f, nextAt - previousAt));
                if (value is JArray)
                    return new JArray(Vector3.LerpUnclamped(Vector(previous, Vector3.zero), Vector(value, Vector3.zero), factor).ToArray());
                return new JValue(Mathf.Lerp((float)previous, (float)value, factor));
            }
            return previous;
        }

        public void Sample(float at)
        {
            foreach (var player in clipPlayers) if (player) player.RestorePose();
            time = Mathf.Clamp(at, 0, duration);
            opacities.Clear();
            foreach (var binding in bindings)
            {
                if (!binding.target) continue;
                if (binding.data == null) binding.data = JObject.Parse(binding.dataJson);
                var data = binding.data;
                var position = Position(Vector(Value(data, "location", time), Vector3.zero));
                var degrees = Vector(Value(data, "rotation", time), Vector3.zero);
                var scale = Scale(Vector(Value(data, "scale", time), Vector3.one));
                var rotation = binding.calibrated
                    ? Quaternion.AngleAxis(degrees.z, binding.axisZ)
                      * Quaternion.AngleAxis(degrees.y, binding.axisY)
                      * Quaternion.AngleAxis(degrees.x, binding.axisX)
                    : Rotation(degrees);
                binding.target.localPosition = binding.delta ? binding.restPosition + position : position;
                binding.target.localRotation = binding.delta ? binding.restRotation * rotation : rotation;
                binding.target.localScale = binding.delta ? Vector3.Scale(binding.restScale, scale) : scale;
                var visible = Value(data, "visible", time);
                binding.target.gameObject.SetActive(visible == null || (bool)visible);
                var alpha = Value(data, "opacity", time);
                opacities[binding.target] = alpha == null ? 1 : Mathf.Clamp01((float)alpha);
            }
            foreach (var renderer in GetComponentsInChildren<Renderer>(true))
            {
                float alpha = 1;
                for (var cursor = renderer.transform; cursor && cursor != transform; cursor = cursor.parent)
                    if (opacities.TryGetValue(cursor, out var localAlpha)) alpha *= localAlpha;
                ApplyOpacity(renderer, alpha);
            }
            foreach (var player in clipPlayers) if (player) player.Sample(time);
            ApplyCamera(time);
            if (sceneCamera)
                foreach (var text in GetComponentsInChildren<TextMesh>(true))
                    text.transform.rotation = sceneCamera.transform.rotation;
        }

        void ApplyOpacity(Renderer renderer, float alpha)
        {
            if (!animatedMaterials.TryGetValue(renderer, out var materials))
            {
                if (alpha >= .9999f) return;
                materials = renderer.sharedMaterials.Select(source => {
                    var material = new Material(Shader.Find("Universal Render Pipeline/Lit"));
                    if (source)
                    {
                        foreach (var name in new[] { "_BaseColorFactor", "_BaseColor", "_Color" })
                            if (source.HasProperty(name)) { material.SetColor("_BaseColor", source.GetColor(name)); break; }
                        foreach (var name in new[] { "_BaseColorTexture", "_BaseMap", "_MainTex" })
                            if (source.HasProperty(name) && source.GetTexture(name)) { material.SetTexture("_BaseMap", source.GetTexture(name)); break; }
                    }
                    material.name = "FrameStudio animated opacity";
                    material.SetFloat("_Surface", 1);
                    material.SetFloat("_SrcBlend", (float)BlendMode.SrcAlpha);
                    material.SetFloat("_DstBlend", (float)BlendMode.OneMinusSrcAlpha);
                    material.SetFloat("_ZWrite", 0);
                    material.EnableKeyword("_SURFACE_TYPE_TRANSPARENT");
                    material.SetOverrideTag("RenderType", "Transparent");
                    material.renderQueue = (int)RenderQueue.Transparent;
                    return material;
                }).ToArray();
                renderer.sharedMaterials = materials;
                animatedMaterials[renderer] = materials;
            }
            foreach (var material in materials)
            {
                var color = material.GetColor("_BaseColor"); color.a = alpha;
                material.SetColor("_BaseColor", color);
            }
        }

        void ApplyCamera(float at)
        {
            if (!sceneCamera || string.IsNullOrEmpty(cameraJson)) return;
            if (cameraData == null) cameraData = JObject.Parse(cameraJson);
            var data = cameraData;
            var keys = ((JArray)data["keyframes"] ?? new JArray()).OfType<JObject>().ToList();
            if (keys.Count == 0) keys.Add(new JObject { ["time"] = 0, ["location"] = data["location"],
                ["target"] = data["target"], ["lens"] = data["lens"], ["ortho_scale"] = data["ortho_scale"] });
            if (data["end_location"] is JArray end && keys.Count == 1)
                keys.Add(new JObject { ["time"] = duration, ["location"] = end,
                    ["target"] = data["target"], ["lens"] = data["lens"], ["ortho_scale"] = data["ortho_scale"] });
            keys = keys.OrderBy(k => (float)k["time"]).ToList();
            var a = keys[0]; var b = keys[keys.Count - 1];
            foreach (var key in keys) { if ((float)key["time"] <= at) a = key; if ((float)key["time"] >= at) { b = key; break; } }
            float f = Mathf.Clamp01((at - (float)a["time"]) / Mathf.Max(.000001f, (float)b["time"] - (float)a["time"]));
            var location = Vector3.Lerp(Vector(a["location"], Vector3.zero), Vector(b["location"], Vector3.zero), f);
            var target = Vector3.Lerp(Vector(a["target"], Vector3.zero), Vector(b["target"], Vector3.zero), f);
            sceneCamera.transform.position = Position(location);
            var direction = Position(target) - sceneCamera.transform.position;
            if (direction.sqrMagnitude > .000001f) sceneCamera.transform.rotation = Quaternion.LookRotation(direction, Vector3.up);
            float lens = Mathf.Lerp((float?)a["lens"] ?? 45, (float?)b["lens"] ?? 45, f);
            // Blender AUTO sensor fit uses the larger image dimension.
            sceneCamera.fieldOfView = 2 * Mathf.Atan(36f / (2 * lens * Mathf.Max(1, sceneCamera.aspect))) * Mathf.Rad2Deg;
            sceneCamera.orthographic = (string)data["projection"] == "orthographic";
            float sizeA = a["ortho_scale"]?.Type == JTokenType.Float || a["ortho_scale"]?.Type == JTokenType.Integer
                ? (float)a["ortho_scale"] : (float?)data["ortho_scale"] ?? 10;
            float sizeB = b["ortho_scale"]?.Type == JTokenType.Float || b["ortho_scale"]?.Type == JTokenType.Integer
                ? (float)b["ortho_scale"] : (float?)data["ortho_scale"] ?? 10;
            sceneCamera.orthographicSize = Mathf.Lerp(sizeA, sizeB, f) / 2;
        }

        void Update()
        {
            var now = Time.realtimeSinceStartupAsDouble;
            if (playPreview) Sample((time + (float)Math.Min(.1, now - previousTime)) % Mathf.Max(.01f, duration));
            previousTime = now;
        }

        void OnValidate() { cameraData = null; if (bindings.Count > 0) Sample(time); }
    }

    static class VectorExtensions
    {
        public static float[] ToArray(this Vector3 value) => new[] { value.x, value.y, value.z };
    }
}
