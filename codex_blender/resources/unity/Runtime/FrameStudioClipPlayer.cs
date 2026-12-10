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
            public bool loop;
            public PlayableGraph graph;
            public AnimationClipPlayable playable;
        }
        readonly List<Entry> entries = new List<Entry>();
        readonly Dictionary<Transform, Tuple<Vector3, Quaternion, Vector3>> rest = new Dictionary<Transform, Tuple<Vector3, Quaternion, Vector3>>();
        Animator animator;
        Avatar ownedAvatar;

        public void Initialize(Transform actor, Dictionary<string, Transform> mapping)
        {
            animator = actor.GetComponent<Animator>() ?? actor.gameObject.AddComponent<Animator>();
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
                    human = human.ToArray(), skeleton = actor.GetComponentsInChildren<Transform>(true).Select(t =>
                        new SkeletonBone { name = t.name, position = t.localPosition, rotation = t.localRotation, scale = t.localScale }).ToArray(),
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

        public void Add(AnimationClip clip, float start, float end, float offset, float speed, bool loop)
        {
            if (!clip || !clip.isHumanMotion || end <= start || speed <= 0)
                throw new InvalidOperationException("Invalid Humanoid clip or interval");
            if (entries.Any(e => Mathf.Max(e.start, start) < Mathf.Min(e.end, end)))
                throw new InvalidOperationException("Overlapping clips on one actor are not supported");
            var graph = PlayableGraph.Create("Frame Studio Humanoid");
            graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
            var playable = AnimationClipPlayable.Create(graph, clip);
            playable.SetApplyFootIK(true);
            var output = AnimationPlayableOutput.Create(graph, "Humanoid", animator);
            output.SetSourcePlayable(playable); graph.Play();
            entries.Add(new Entry { clip=clip, start=start, end=end, offset=offset, speed=speed, loop=loop,
                graph=graph, playable=playable });
        }

        public void Sample(float at)
        {
            var entry = entries.FirstOrDefault(e => at >= e.start && at <= e.end);
            if (entry == null) return;
            float time = (at-entry.start)*entry.speed+entry.offset;
            time = entry.loop ? Mathf.Repeat(time,entry.clip.length) : Mathf.Clamp(time,0,entry.clip.length);
            var root = animator.transform;
            var position=root.localPosition; var rotation=root.localRotation; var scale=root.localScale;
            entry.playable.SetTime(time); entry.graph.Evaluate(0);
            // Placement/root trajectory remains authored by the scene planner.
            root.localPosition=position;root.localRotation=rotation;root.localScale=scale;
        }

        public void RestorePose()
        {
            foreach (var pair in rest)
                if (pair.Key) { pair.Key.localPosition=pair.Value.Item1;pair.Key.localRotation=pair.Value.Item2;pair.Key.localScale=pair.Value.Item3; }
        }

        void OnDestroy()
        {
            foreach (var entry in entries) if (entry.graph.IsValid()) entry.graph.Destroy();
            if (ownedAvatar) { if (Application.isPlaying) Destroy(ownedAvatar); else DestroyImmediate(ownedAvatar); }
        }
    }
}
