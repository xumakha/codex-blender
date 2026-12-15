using System;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;

namespace FrameStudio.Editor
{
    internal static class FrameStudioLook
    {
        // Keep existing saved scenes on the profile they were authored with.
        const string ProfilePath = "Assets/FrameStudio/SoftWarmV5.asset";

        // URP exposes the support switches as read-only properties outside its assembly.
        // Limit overrides to the duration of the bridge job, including cancellation/reload.
        internal static Action EnableShadows(UniversalRenderPipelineAsset pipeline)
        {
            float distance = pipeline.shadowDistance;
            int cascades = pipeline.shadowCascadeCount;
            var settings = new SerializedObject(pipeline);
            var disabled = new[] { "m_MainLightShadowsSupported", "m_AnyShadowsSupported", "m_SoftShadowsSupported" }
                .Where(key => settings.FindProperty(key)?.boolValue == false).ToArray();
            void Toggle(bool enabled)
            {
                if (disabled.Length == 0) return;
                var current = new SerializedObject(pipeline);
                foreach (var key in disabled) current.FindProperty(key).boolValue = enabled;
                current.ApplyModifiedPropertiesWithoutUndo();
            }
            Toggle(true);
            pipeline.shadowDistance = Mathf.Clamp(distance, 35f, 65f);
            pipeline.shadowCascadeCount = Mathf.Max(3, cascades);
            return () =>
            {
                if (!pipeline) return;
                pipeline.shadowDistance = distance;
                pipeline.shadowCascadeCount = cascades;
                Toggle(false);
            };
        }

        internal static void EnsureRenderer()
        {
            var pipeline = GraphicsSettings.currentRenderPipeline as UniversalRenderPipelineAsset;
            if (!pipeline) throw new InvalidOperationException("Frame Studio requires an active URP asset");
            var settings = new SerializedObject(pipeline);
            var index = settings.FindProperty("m_DefaultRendererIndex").intValue;
            var data = settings.FindProperty("m_RendererDataList").GetArrayElementAtIndex(index)
                .objectReferenceValue as UniversalRendererData;
            if (!data) throw new InvalidOperationException("Frame Studio needs the URP Universal Renderer");

            var features = data.rendererFeatures.OfType<ScreenSpaceAmbientOcclusion>();
            if (features.Any(feature => feature && feature.isActive)) return;
            var ao = features.FirstOrDefault(feature => feature);
            if (!ao)
            {
                ao = ScriptableObject.CreateInstance<ScreenSpaceAmbientOcclusion>();
                ao.name = "ScreenSpaceAmbientOcclusion";
                var serialized = new SerializedObject(ao);
                var options = serialized.FindProperty("m_Settings");
                options.FindPropertyRelative("Intensity").floatValue = .45f;
                options.FindPropertyRelative("Radius").floatValue = .25f;
                options.FindPropertyRelative("DirectLightingStrength").floatValue = .25f;
                serialized.ApplyModifiedPropertiesWithoutUndo();
                AssetDatabase.AddObjectToAsset(ao, data);
                data.rendererFeatures.Add(ao);
                var renderer = new SerializedObject(data);
                var map = renderer.FindProperty("m_RendererFeatureMap");
                map.arraySize = data.rendererFeatures.Count;
                AssetDatabase.TryGetGUIDAndLocalFileIdentifier(ao, out string _, out long id);
                map.GetArrayElementAtIndex(map.arraySize - 1).longValue = id;
                renderer.ApplyModifiedPropertiesWithoutUndo();
            }
            ao.SetActive(true);
            data.SetDirty();
            EditorUtility.SetDirty(ao);
            EditorUtility.SetDirty(data);
            AssetDatabase.SaveAssetIfDirty(data);
        }

        static VolumeProfile Profile()
        {
            var profile = AssetDatabase.LoadAssetAtPath<VolumeProfile>(ProfilePath);
            if (profile) return profile;
            profile = ScriptableObject.CreateInstance<VolumeProfile>();
            profile.Add<Tonemapping>().mode.Override(TonemappingMode.None);
            profile.Add<WhiteBalance>().temperature.Override(1f);
            var grade = profile.Add<ColorAdjustments>();
            grade.postExposure.Override(.16f);
            grade.contrast.Override(-3f);
            grade.colorFilter.Override(new Color(1f, .989f, 1f));
            grade.saturation.Override(18f);
            var bloom = profile.Add<Bloom>();
            bloom.threshold.Override(1.12f);
            bloom.intensity.Override(.09f);
            profile.Add<Vignette>().intensity.Override(.06f);
            AssetDatabase.CreateAsset(profile, ProfilePath);
            foreach (var component in profile.components) AssetDatabase.AddObjectToAsset(component, profile);
            EditorUtility.SetDirty(profile);
            AssetDatabase.SaveAssetIfDirty(profile);
            return profile;
        }

        internal static void Apply(Camera camera, Color background, float ambient, string scenePath)
        {
            var volume = camera.gameObject.AddComponent<Volume>();
            volume.isGlobal = true;
            volume.priority = 100;
            volume.sharedProfile = Profile();
            var extra = camera.GetUniversalAdditionalCameraData();
            extra.renderPostProcessing = true;
            extra.volumeLayerMask = 1 << volume.gameObject.layer;
            camera.allowHDR = true;
            camera.backgroundColor = background;
            camera.clearFlags = CameraClearFlags.Skybox;
            string path = System.IO.Path.ChangeExtension(scenePath, ".mat");
            var sky = AssetDatabase.LoadAssetAtPath<Material>(path);
            if (!sky)
            {
                sky = new Material(Shader.Find("FrameStudio/Soft Sky"));
                AssetDatabase.CreateAsset(sky, path);
            }
            sky.SetColor("_Tint", background);
            EditorUtility.SetDirty(sky);
            AssetDatabase.SaveAssetIfDirty(sky);
            RenderSettings.skybox = sky;
            RenderSettings.ambientMode = AmbientMode.Trilight;
            var tint = Color.Lerp(Color.white, background, .32f) * Mathf.Clamp(ambient, .05f, 2f);
            RenderSettings.ambientSkyColor = tint * 1.12f;
            RenderSettings.ambientEquatorColor = tint * new Color(1.02f, 1f, .99f);
            RenderSettings.ambientGroundColor = tint * new Color(.88f, .77f, .68f);
        }
    }
}
