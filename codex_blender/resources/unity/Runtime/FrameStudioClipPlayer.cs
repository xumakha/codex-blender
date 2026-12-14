using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;

namespace FrameStudio
{
    // Manual time sampling gives the same pose for preview, resume and final frames.
    public sealed class FrameStudioClipPlayer : MonoBehaviour
    {
        sealed class Entry
        {
            public AnimationClip clip;
            public float start, end, offset, speed;
            public bool loop, groundFeet;
            public Transform prop, hand;
            public Vector3 handle, palm;
            public PlayableGraph graph;
            public AnimationClipPlayable playable;
        }
        readonly List<Entry> entries = new List<Entry>();
        readonly Dictionary<Transform, Tuple<Vector3, Quaternion, Vector3>> rest = new Dictionary<Transform, Tuple<Vector3, Quaternion, Vector3>>();
        Animator animator;
        Avatar ownedAvatar;
        public IEnumerable<Transform> MappedBones { get; private set; } = Array.Empty<Transform>();
        Transform hips, assembly;
        readonly List<(Transform foot, Vector3 local)> soles = new List<(Transform,Vector3)>();
        float floor = float.PositiveInfinity;

        public void RegisterSole(Transform model, Transform pelvis, Transform foot, Vector3 low, Vector3 high)
        {
            hips = pelvis;
            assembly = model;
            floor = Mathf.Min(floor, low.y);
            foreach (float x in new[]{low.x,high.x})
                foreach (float z in new[]{low.z,high.z})
                    soles.Add((foot, foot.InverseTransformPoint(model.TransformPoint(x,low.y,z))));
        }

        static SkeletonBone[] ReferencePose(Transform actor, Dictionary<string, Transform> bones)
        {
            // Library rigs often rest with arms down. Supply a T-pose to Mecanim
            // without changing the authored bind transforms or joint offsets.
            var original = new Dictionary<Transform, Quaternion>();
            void Align(string from, string to, Vector3 direction)
            {
                var joint = bones[from];
                original[joint] = joint.localRotation;
                joint.rotation = Quaternion.FromToRotation(bones[to].position - joint.position, direction) * joint.rotation;
            }
            try
            {
                foreach (string side in new[]{"Left","Right"})
                {
                    var outward = side=="Left" ? -actor.right : actor.right;
                    Align(side+"UpperArm",side+"LowerArm",outward);
                    Align(side+"LowerArm",side+"Hand",outward);
                    Align(side+"UpperLeg",side+"LowerLeg",-actor.up);
                    Align(side+"LowerLeg",side+"Foot",-actor.up);
                }
                return actor.GetComponentsInChildren<Transform>(true).Select(t =>
                    new SkeletonBone { name=t.name, position=t.localPosition, rotation=t.localRotation, scale=t.localScale }).ToArray();
            }
            finally { foreach (var pair in original) pair.Key.localRotation = pair.Value; }
        }

        public void Initialize(Transform actor, Dictionary<string, Transform> mapping)
        {
            MappedBones = mapping.Values.ToArray();
            animator = actor.GetComponent<Animator>();
            if (!animator) animator = actor.gameObject.AddComponent<Animator>();
            if (mapping.Count > 0)
            {
                var human = new List<HumanBone>();
                foreach (var pair in mapping)
                {
                    if (!Enum.TryParse(pair.Key, out HumanBodyBones role) || role == HumanBodyBones.LastBone)
                        throw new InvalidOperationException("Unknown Humanoid role: " + pair.Key);
                    human.Add(new HumanBone { boneName = pair.Value.name, humanName = HumanTrait.BoneName[(int)role],
                        limit = new HumanLimit { useDefaultValues = true } });
                }
                var description = new HumanDescription {
                    human = human.ToArray(), skeleton = ReferencePose(actor, mapping),
                    upperArmTwist = .5f, lowerArmTwist = .5f, upperLegTwist = .5f, lowerLegTwist = .5f,
                    armStretch = .05f, legStretch = .05f, feetSpacing = 0 };
                ownedAvatar = AvatarBuilder.BuildHumanAvatar(actor.gameObject, description);
                if (!ownedAvatar || !ownedAvatar.isValid || !ownedAvatar.isHuman)
                    throw new InvalidOperationException("The declared rig is not a valid Humanoid Avatar; retain authored animation or repair its mapping.");
                animator.avatar = ownedAvatar;
            }
            if (!animator.avatar || !animator.avatar.isValid || !animator.avatar.isHuman)
                throw new InvalidOperationException("Mixamo clips require a validated Humanoid Avatar.");
            animator.enabled = true; animator.applyRootMotion = false;
            animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
            foreach (var bone in actor.GetComponentsInChildren<Transform>(true))
                rest[bone] = Tuple.Create(bone.localPosition, bone.localRotation, bone.localScale);
        }

        public void Add(AnimationClip clip, float start, float end, float offset, float speed, bool loop,
                        bool groundFeet=true, Transform prop=null, Transform hand=null,
                        Vector3 handle=default, Vector3 palm=default)
        {
            if (!clip || !clip.isHumanMotion || end <= start || speed <= 0)
                throw new InvalidOperationException("Invalid Humanoid clip or interval");
            if (entries.Any(e => Mathf.Max(e.start, start) < Mathf.Min(e.end, end)))
                throw new InvalidOperationException("Overlapping clips on one actor are not supported");
            var graph = PlayableGraph.Create("Frame Studio Humanoid");
            graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
            var playable = AnimationClipPlayable.Create(graph, clip);
            playable.SetApplyFootIK(!ownedAvatar);
            var output = AnimationPlayableOutput.Create(graph, "Humanoid", animator);
            output.SetSourcePlayable(playable); graph.Play();
            entries.Add(new Entry { clip=clip, start=start, end=end, offset=offset, speed=speed, loop=loop,
                graph=graph, playable=playable, groundFeet=groundFeet, prop=prop, hand=hand, handle=handle, palm=palm });
        }

        void Evaluate(Entry entry, float at)
        {
            float time = (at-entry.start)*entry.speed+entry.offset;
            time = entry.loop ? Mathf.Repeat(time,entry.clip.length) : Mathf.Clamp(time,0,entry.clip.length);
            var root = animator.transform;
            var position=root.localPosition; var rotation=root.localRotation; var scale=root.localScale;
            entry.playable.SetTime(time); entry.graph.Evaluate(0);
            // Placement/root trajectory remains authored by the scene planner.
            root.localPosition=position;root.localRotation=rotation;root.localScale=scale;
        }

        public void Sample(float at)
        {
            var entry = entries.FirstOrDefault(e => at >= e.start && at <= e.end);
            if (entry == null) return;
            // Recompute both poses at absolute times, including on seeks and resume.
            float blend = Mathf.Min(.15f, (entry.end-entry.start)*.25f);
            var previous = at-entry.start < blend
                ? entries.FirstOrDefault(e => e != entry && Mathf.Abs(e.end-entry.start)<.0001f) : null;
            if (previous != null)
            {
                Evaluate(previous,previous.end);
                var pose = rest.Keys.Select(t => (bone:t, position:t.localPosition, rotation:t.localRotation)).ToArray();
                Evaluate(entry,at);
                float weight = Mathf.SmoothStep(0,1,(at-entry.start)/blend);
                foreach (var item in pose)
                {
                    item.bone.localPosition = Vector3.Lerp(item.position,item.bone.localPosition,weight);
                    item.bone.localRotation = Quaternion.Slerp(item.rotation,item.bone.localRotation,weight);
                }
            }
            else Evaluate(entry,at);
            if (entry.groundFeet && hips && soles.Count == 8)
            {
                // Humanoid root height is measured on the source avatar. Anchor
                // the lowest boot to the target's authored local support plane.
                float bottom = soles.Min(s => assembly.InverseTransformPoint(s.foot.TransformPoint(s.local)).y);
                hips.position += assembly.TransformVector(Vector3.up*(floor-bottom));
            }
            if (entry.prop && entry.hand)
                entry.prop.position = entry.hand.TransformPoint(entry.palm) - entry.prop.TransformVector(entry.handle);
        }

        public void RestorePose()
        {
            foreach (var pair in rest)
                if (pair.Key) { pair.Key.localPosition=pair.Value.Item1;pair.Key.localRotation=pair.Value.Item2;pair.Key.localScale=pair.Value.Item3; }
        }

        void OnDestroy() => Release();

        public void Release()
        {
            foreach (var entry in entries) if (entry.graph.IsValid()) entry.graph.Destroy();
            entries.Clear();
            if (ownedAvatar) { if (Application.isPlaying) Destroy(ownedAvatar); else DestroyImmediate(ownedAvatar); }
        }
    }
}
