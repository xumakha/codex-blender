// Execute this trusted method body with Unity MCP execute_code. Uses installed
// Unity Timeline sample assets only as temporary QA fixtures, never as Mixamo content.
var project = System.IO.Directory.GetParent(UnityEngine.Application.dataPath).FullName;
var caches = System.IO.Directory.GetDirectories(System.IO.Path.Combine(project,"Library/PackageCache"),"com.unity.timeline@*");
var samples = System.IO.Path.Combine(caches[0],"Samples~/GameplaySequenceDemo");
var sourceModel = System.IO.Path.Combine(samples,"Character/Models/DefaultMale.fbx");
var sourceClip = System.IO.Path.Combine(samples,"Animation/Victory-anim1.fbx");
string assetRoot = "Assets/FrameStudioQA/humanoid-"+System.Guid.NewGuid().ToString("N");
var absolute = System.IO.Path.GetFullPath(System.IO.Path.Combine(project,assetRoot));
var allowed = System.IO.Path.GetFullPath(System.IO.Path.Combine(project,"Assets/FrameStudioQA"))+System.IO.Path.DirectorySeparatorChar;
if (!absolute.StartsWith(allowed,System.StringComparison.OrdinalIgnoreCase)) throw new System.Exception("QA path outside isolated folder");
System.IO.Directory.CreateDirectory(absolute);
string modelPath=assetRoot+"/Actor.fbx",clipPath=assetRoot+"/Motion.fbx";
foreach (var pair in new[]{new[]{sourceModel,modelPath},new[]{sourceClip,clipPath}})
{
    System.IO.File.Copy(pair[0],pair[1]);
    var meta=System.IO.File.ReadAllText(pair[0]+".meta");
    meta=System.Text.RegularExpressions.Regex.Replace(meta,@"(?m)^guid: [a-f0-9]+","guid: "+System.Guid.NewGuid().ToString("N"));
    System.IO.File.WriteAllText(pair[1]+".meta",meta);
}
UnityEditor.AssetDatabase.ImportAsset(modelPath,UnityEditor.ImportAssetOptions.ForceSynchronousImport);
var prefab=UnityEditor.AssetDatabase.LoadAssetAtPath<UnityEngine.GameObject>(modelPath);
var originalAvatar=prefab.GetComponentInChildren<UnityEngine.Animator>(true).avatar;
if (!originalAvatar || !originalAvatar.isValid || !originalAvatar.isHuman) throw new System.Exception("Fixture Avatar is not Humanoid");
var importer=(UnityEditor.ModelImporter)UnityEditor.AssetImporter.GetAtPath(clipPath);
if (importer==null) { UnityEditor.AssetDatabase.ImportAsset(clipPath,UnityEditor.ImportAssetOptions.ForceSynchronousImport);importer=(UnityEditor.ModelImporter)UnityEditor.AssetImporter.GetAtPath(clipPath); }
importer.animationType=UnityEditor.ModelImporterAnimationType.Human;
importer.avatarSetup=UnityEditor.ModelImporterAvatarSetup.CopyFromOther;importer.sourceAvatar=originalAvatar;
importer.importAnimation=true;importer.SaveAndReimport();
UnityEngine.AnimationClip clip=null;
foreach (var asset in UnityEditor.AssetDatabase.LoadAllAssetsAtPath(clipPath))
    if (asset is UnityEngine.AnimationClip && !asset.name.StartsWith("__preview__")) { clip=(UnityEngine.AnimationClip)asset;break; }
if (!clip || !clip.isHumanMotion) throw new System.Exception("Fixture clip was not imported as Humanoid");
var previous=UnityEngine.SceneManagement.SceneManager.GetActiveScene();
var scene=UnityEditor.SceneManagement.EditorSceneManager.NewScene(UnityEditor.SceneManagement.NewSceneSetup.EmptyScene,UnityEditor.SceneManagement.NewSceneMode.Additive);
UnityEngine.RenderTexture render=null;UnityEngine.Texture2D pixels=null;UnityEngine.Material material=null;
try {
var actor=UnityEngine.Object.Instantiate(prefab);UnityEngine.SceneManagement.SceneManager.MoveGameObjectToScene(actor,scene);
var animator=actor.GetComponentInChildren<UnityEngine.Animator>(true);animator.enabled=false;
var mapping=new System.Collections.Generic.Dictionary<string,UnityEngine.Transform>();
foreach (UnityEngine.HumanBodyBones role in System.Enum.GetValues(typeof(UnityEngine.HumanBodyBones)))
{
    if (role==UnityEngine.HumanBodyBones.LastBone)continue;
    var bone=animator.GetBoneTransform(role);if (bone)mapping[role.ToString()]=bone;
}
var player=animator.gameObject.AddComponent<FrameStudio.FrameStudioClipPlayer>();
player.Initialize(animator.transform,mapping);player.Add(clip,0,clip.length,0,1,false);
var nodes=actor.GetComponentsInChildren<UnityEngine.Transform>(true);
foreach (var node in nodes)node.gameObject.layer=31;
var skins=actor.GetComponentsInChildren<UnityEngine.SkinnedMeshRenderer>(true);
material=new UnityEngine.Material(UnityEngine.Shader.Find("Universal Render Pipeline/Lit"));material.color=new UnityEngine.Color(.74f,.6f,.42f);
foreach(var skin in skins) { skin.sharedMaterial=material;skin.updateWhenOffscreen=true; }
var bounds=skins[0].bounds;foreach(var skin in skins)bounds.Encapsulate(skin.bounds);
var cameraObject=new UnityEngine.GameObject("QA Camera");UnityEngine.SceneManagement.SceneManager.MoveGameObjectToScene(cameraObject,scene);
var camera=cameraObject.AddComponent<UnityEngine.Camera>();camera.cullingMask=1<<31;
cameraObject.AddComponent<UnityEngine.Rendering.Universal.UniversalAdditionalCameraData>();
camera.transform.position=bounds.center+new UnityEngine.Vector3(2,1,-5)*UnityEngine.Mathf.Max(bounds.extents.y,1);
camera.transform.LookAt(bounds.center);camera.clearFlags=UnityEngine.CameraClearFlags.SolidColor;camera.backgroundColor=new UnityEngine.Color(.13f,.15f,.17f);
var lightObject=new UnityEngine.GameObject("QA Light");UnityEngine.SceneManagement.SceneManager.MoveGameObjectToScene(lightObject,scene);
var light=lightObject.AddComponent<UnityEngine.Light>();light.type=UnityEngine.LightType.Directional;light.intensity=1.5f;light.cullingMask=1<<31;
light.transform.rotation=UnityEngine.Quaternion.Euler(45,-25,0);
render=new UnityEngine.RenderTexture(384,512,24);render.Create();
pixels=new UnityEngine.Texture2D(384,512,UnityEngine.TextureFormat.RGB24,false);
var bridge=Newtonsoft.Json.Linq.JObject.Parse(System.IO.File.ReadAllText(System.IO.Path.Combine(project,"FrameStudioJobs/bridge-config.json")));
var output=System.IO.Path.Combine((string)bridge["output_root"],"humanoid-clip-qa");System.IO.Directory.CreateDirectory(output);
UnityEngine.Quaternion[] first=null,last=null;
for(int index=0;index<4;index++)
{
    float time=index==3?0:clip.length*index*.25f;
    player.RestorePose();player.Sample(time);
    var pose=new UnityEngine.Quaternion[nodes.Length];for(int k=0;k<nodes.Length;k++)pose[k]=nodes[k].localRotation;
    if(index==0)first=pose;if(index==2)last=pose;
    var request=new UnityEngine.Rendering.Universal.UniversalRenderPipeline.SingleCameraRequest{destination=render};
    UnityEngine.Rendering.RenderPipeline.SubmitRenderRequest(camera,request);
    var old=UnityEngine.RenderTexture.active;UnityEngine.RenderTexture.active=render;
    pixels.ReadPixels(new UnityEngine.Rect(0,0,384,512),0,0);pixels.Apply();UnityEngine.RenderTexture.active=old;
    System.IO.File.WriteAllBytes(System.IO.Path.Combine(output,"frame-"+index+".png"),pixels.EncodeToPNG());
    if(index==3)for(int k=0;k<nodes.Length;k++)if(UnityEngine.Quaternion.Angle(first[k],pose[k])>.02f)throw new System.Exception("Absolute sampling changed on seek: "+nodes[k].name);
}
float movement=0;for(int k=0;k<nodes.Length;k++)movement=UnityEngine.Mathf.Max(movement,UnityEngine.Quaternion.Angle(first[k],last[k]));
if(movement<1)throw new System.Exception("Clip did not move the character");
var report=new{passed=true,clip=clip.name,humanoid_mapping=true,manual_sampling=true,seek_repeatable=true,movement_degrees=movement,rendered_frames=4,fixture_root=assetRoot};
System.IO.File.WriteAllText(System.IO.Path.Combine(output,"report.json"),Newtonsoft.Json.JsonConvert.SerializeObject(report,Newtonsoft.Json.Formatting.Indented));
return report;
} finally {
 if(render){render.Release();UnityEngine.Object.DestroyImmediate(render);}
 if(pixels)UnityEngine.Object.DestroyImmediate(pixels);
 if(scene.IsValid() && scene.isLoaded)UnityEditor.SceneManagement.EditorSceneManager.CloseScene(scene,true);
 UnityEngine.SceneManagement.SceneManager.SetActiveScene(previous);
 if(material)UnityEngine.Object.DestroyImmediate(material);
}
