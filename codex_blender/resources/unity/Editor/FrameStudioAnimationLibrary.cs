using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using Newtonsoft.Json.Linq;
using UnityEditor;
using UnityEngine;

namespace FrameStudio.Editor
{
    public sealed class FrameStudioMixamoImporter : AssetPostprocessor
    {
        internal const string Root = "Assets/FrameStudio/Library/animations/mixamo/";
        void OnPreprocessModel()
        {
            if (!assetPath.StartsWith(Root, StringComparison.Ordinal) || !assetPath.EndsWith(".fbx", StringComparison.OrdinalIgnoreCase)) return;
            var importer=(ModelImporter)assetImporter;
            importer.importAnimation=true;
            importer.animationType=ModelImporterAnimationType.Human;
            importer.avatarSetup=ModelImporterAvatarSetup.CreateFromThisModel;
        }
        static void OnPostprocessAllAssets(string[] imported, string[] deleted, string[] moved, string[] previous)
        {
            if (imported.Concat(deleted).Concat(moved).Any(p => p.StartsWith(Root,StringComparison.Ordinal)))
                EditorApplication.delayCall += FrameStudioAnimationLibrary.Export;
        }
    }

    [InitializeOnLoad]
    public static class FrameStudioAnimationLibrary
    {
        static double nextPoll;
        static string stamp="";
        static FrameStudioAnimationLibrary() { EditorApplication.update += Tick; EditorApplication.delayCall += Export; }
        static void Tick()
        {
            if (EditorApplication.isCompiling || EditorApplication.isUpdating || FrameStudioRenderer.IsRendering
                || EditorApplication.timeSinceStartup < nextPoll) return;
            nextPoll=EditorApplication.timeSinceStartup+2;
            if (!Directory.Exists(FrameStudioMixamoImporter.Root)) return;
            string current=string.Join("|", Directory.GetFiles(FrameStudioMixamoImporter.Root,"*.fbx")
                .OrderBy(p=>p).Select(p=>p+File.GetLastWriteTimeUtc(p).Ticks));
            if (current==stamp)return;stamp=current;
            AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);Export();
        }
        static readonly System.Collections.Generic.Dictionary<string,float> strides=new System.Collections.Generic.Dictionary<string,float>();

        // Stance-foot ground speed per unit humanScale, measured on the clip's own skeleton.
        // "In place" Mixamo cycles report no averageSpeed, yet walking feet still travel.
        static float Stride(string path, AnimationClip clip)
        {
            if (!clip.isHumanMotion) return 0;
            string key=path+"|"+clip.name+"|"+File.GetLastWriteTimeUtc(path).Ticks;
            if (strides.TryGetValue(key,out float known)) return known;
            float result=0; GameObject actor=null;
            try
            {
                var model=AssetDatabase.LoadAssetAtPath<GameObject>(path);
                var avatar=AssetDatabase.LoadAllAssetsAtPath(path).OfType<Avatar>().FirstOrDefault(a=>a.isValid&&a.isHuman);
                if (model&&avatar)
                {
                    actor=UnityEngine.Object.Instantiate(model); actor.hideFlags=HideFlags.HideAndDontSave;
                    var animator=actor.GetComponent<Animator>()??actor.AddComponent<Animator>();
                    animator.avatar=avatar;
                    float scale=animator.humanScale>0?animator.humanScale:1;
                    result=FrameStudio.FrameStudioClipPlayer.StanceSpeed(animator,clip)/scale;
                }
            }
            catch (Exception error) { Debug.LogWarning("Frame Studio stride measurement skipped for "+path+": "+error.Message); }
            finally { if (actor) UnityEngine.Object.DestroyImmediate(actor); }
            strides[key]=result; return result;
        }

        public static void Export()
        {
            if (EditorApplication.isCompiling || EditorApplication.isUpdating) return;
            var clips=new JArray();
            if (AssetDatabase.IsValidFolder(FrameStudioMixamoImporter.Root.TrimEnd('/')))
                foreach (string guid in AssetDatabase.FindAssets("t:AnimationClip", new[]{FrameStudioMixamoImporter.Root.TrimEnd('/')}))
                {
                    string path=AssetDatabase.GUIDToAssetPath(guid);
                    string name=Path.GetFileNameWithoutExtension(path);
                    string sidecar=Path.ChangeExtension(path,".json");
                    if (File.Exists(sidecar)) { try { name=(string)JObject.Parse(File.ReadAllText(sidecar))["name"] ?? name; } catch { } }
                    foreach (var clip in AssetDatabase.LoadAllAssetsAtPath(path).OfType<AnimationClip>())
                    {
                        if (clip.name.StartsWith("__preview__",StringComparison.Ordinal))continue;
                        string id;
                        using (var hash=SHA256.Create()) id=BitConverter.ToString(hash.ComputeHash(Encoding.UTF8.GetBytes(path+"|"+clip.name))).Replace("-","").ToLowerInvariant().Substring(0,24);
                        var travel=clip.averageSpeed; travel.y=0;
                        clips.Add(new JObject { ["id"]=id,["name"]=name,["clip_name"]=clip.name,
                            ["asset_path"]=path,["length"]=clip.length,["human_motion"]=clip.isHumanMotion,["source"]="mixamo",
                            ["average_speed"]=Math.Round(travel.magnitude,4),["looping"]=clip.isLooping,
                            ["stride_speed"]=Math.Round(Stride(path,clip),4) });
                    }
                }
            string inbox=Path.Combine(Directory.GetParent(Application.dataPath).FullName,"FrameStudioJobs");
            Directory.CreateDirectory(inbox);
            string destination=Path.Combine(inbox,"animation-catalog.json");
            File.WriteAllText(destination,new JObject { ["version"]=1,["clips"]=clips }.ToString());
        }
    }
}
