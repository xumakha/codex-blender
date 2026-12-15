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
            public float start, end, offset, speed, blendIn = -1;
            public bool loop, groundFeet;
            public Transform prop, hand;
            public Vector3 handle, palm;
            public PlayableGraph graph;
            public AnimationClipPlayable playable;
        }
        readonly List<Entry> entries = new List<Entry>();
        sealed class Reach
        {
            public Transform upper, lower, hand, finger, target;
            public Vector3 local;
            public float start, contact, release, end, lean;
        }
        readonly List<Reach> reaches = new List<Reach>();
        readonly Dictionary<Transform, Tuple<Vector3, Quaternion, Vector3>> rest = new Dictionary<Transform, Tuple<Vector3, Quaternion, Vector3>>();
        Animator animator;
        Avatar ownedAvatar;
        public IEnumerable<Transform> MappedBones { get; private set; } = Array.Empty<Transform>();
        Transform hips, assembly;
        (Transform bone, Vector3 position, Quaternion rotation, Vector3 scale)[] keyed =
            Array.Empty<(Transform, Vector3, Quaternion, Vector3)>();

        public void PreserveTracks(HashSet<Transform> tracks)
        {
            keyed = MappedBones.Where(tracks.Contains)
                .Select(t => (t, t.localPosition, t.localRotation, t.localScale)).ToArray();
        }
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

        /// World ground speed (m/s) of a locomotion clip on this rig, with root motion held in place:
        /// the lower (stance) foot moves backward at walking speed. Median over one cycle; 0 if idle
        /// or not measurable. Bones are restored afterwards.
        public static float StanceSpeed(Animator animator, AnimationClip clip)
        {
            if (!animator || !clip || !animator.isHuman || clip.length <= 0) return 0;
            var left = animator.GetBoneTransform(HumanBodyBones.LeftFoot);
            var right = animator.GetBoneTransform(HumanBodyBones.RightFoot);
            if (!left || !right) return 0;
            var bones = animator.GetComponentsInChildren<Transform>(true);
            var saved = bones.Select(b => Tuple.Create(b.localPosition, b.localRotation, b.localScale)).ToArray();
            bool rootMotion = animator.applyRootMotion;
            var graph = PlayableGraph.Create("Frame Studio stride");
            try
            {
                animator.applyRootMotion = false;
                graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
                var playable = AnimationClipPlayable.Create(graph, clip);
                playable.SetApplyFootIK(false);
                var output = AnimationPlayableOutput.Create(graph, "Stride", animator);
                output.SetSourcePlayable(playable); graph.Play();
                var root = animator.transform;
                int samples = Mathf.Clamp(Mathf.RoundToInt(clip.length * 60), 12, 360);
                float step = clip.length / samples;
                var speeds = new List<float>();
                Vector3 lastLeft = default, lastRight = default;
                for (int i = 0; i <= samples; i++)
                {
                    playable.SetTime(i * step); graph.Evaluate(0);
                    Vector3 l = left.position - root.position, r = right.position - root.position;
                    if (i > 0)
                    {
                        var moved = l.y <= r.y ? l - lastLeft : r - lastRight; moved.y = 0;
                        speeds.Add(moved.magnitude / step);
                    }
                    lastLeft = l; lastRight = r;
                }
                speeds.Sort();
                return speeds.Count == 0 ? 0 : speeds[speeds.Count / 2];
            }
            finally
            {
                graph.Destroy();
                animator.applyRootMotion = rootMotion;
                for (int i = 0; i < bones.Length; i++)
                {
                    bones[i].localPosition = saved[i].Item1; bones[i].localRotation = saved[i].Item2;
                    bones[i].localScale = saved[i].Item3;
                }
            }
        }

        public void Add(AnimationClip clip, float start, float end, float offset, float speed, bool loop,
                        bool groundFeet=true, Transform prop=null, Transform hand=null,
                        Vector3 handle=default, Vector3 palm=default, float blendIn=-1, float travelSpeed=0)
        {
            if (!clip || !clip.isHumanMotion || end <= start || speed <= 0)
                throw new InvalidOperationException("Invalid Humanoid clip or interval");
            if (travelSpeed > 0)
            {
                // Retime a locomotion cycle so its stride covers the planned placement path: feet stay planted.
                // Mixamo "in place" cycles carry no root travel, so measure the stance foot on this rig.
                // Idle shuffles measure ~0.25 humanScale/s; only a real stride may set the pace.
                float stride = StanceSpeed(animator, clip);
                if (stride < .4f * (animator ? animator.humanScale : 1))
                {
                    var root = clip.averageSpeed; root.y = 0;
                    stride = root.magnitude * (animator ? animator.humanScale : 1);
                }
                if (stride > .05f) speed = Mathf.Clamp(travelSpeed / stride, .4f, 2.5f);
            }
            if (entries.Any(e => Mathf.Max(e.start, start) < Mathf.Min(e.end, end)))
                throw new InvalidOperationException("Overlapping clips on one actor are not supported");
            var graph = PlayableGraph.Create("Frame Studio Humanoid");
            graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
            var playable = AnimationClipPlayable.Create(graph, clip);
            playable.SetApplyFootIK(!ownedAvatar);
            var output = AnimationPlayableOutput.Create(graph, "Humanoid", animator);
            output.SetSourcePlayable(playable); graph.Play();
            entries.Add(new Entry { clip=clip, start=start, end=end, offset=offset, speed=speed, loop=loop,
                graph=graph, playable=playable, groundFeet=groundFeet, prop=prop, hand=hand, handle=handle, palm=palm,
                blendIn=blendIn });
        }

        public void AddReach(string handRole, Transform target, Vector3 local, float start, float contact,
                             float release, float end, float lean)
        {
            bool left = handRole == "LeftHand";
            if (!left && handRole != "RightHand") throw new InvalidOperationException("Reach hand must be LeftHand or RightHand");
            var upper = animator.GetBoneTransform(left ? HumanBodyBones.LeftUpperArm : HumanBodyBones.RightUpperArm);
            var lower = animator.GetBoneTransform(left ? HumanBodyBones.LeftLowerArm : HumanBodyBones.RightLowerArm);
            var hand = animator.GetBoneTransform(left ? HumanBodyBones.LeftHand : HumanBodyBones.RightHand);
            if (!upper || !lower || !hand || !target || !(start < contact && contact <= release && release < end))
                throw new InvalidOperationException("Reach needs a mapped arm, a target and ordered times");
            var finger = animator.GetBoneTransform(left ? HumanBodyBones.LeftMiddleProximal : HumanBodyBones.RightMiddleProximal);
            reaches.Add(new Reach { upper=upper, lower=lower, hand=hand, finger=finger, target=target, local=local,
                start=start, contact=contact, release=release, end=end, lean=lean });
        }

        static float ReachWeight(Reach r, float at)
        {
            if (at <= r.start || at >= r.end) return 0;
            if (at < r.contact) return Mathf.SmoothStep(0, 1, (at - r.start) / (r.contact - r.start));
            if (at <= r.release) return 1;
            return Mathf.SmoothStep(0, 1, (r.end - at) / (r.end - r.release));
        }

        // Analytic two-bone IK (law of cosines), elbow kept in its current bend plane.
        void SolveArm(Reach r, Vector3 goal, float weight)
        {
            Transform a = r.upper, b = r.lower, c = r.hand;
            var la = a.localRotation; var lb = b.localRotation;
            Vector3 pa = a.position, pb = b.position, pc = c.position;
            float lab = (pb - pa).magnitude, lcb = (pc - pb).magnitude;
            if (lab < 1e-4f || lcb < 1e-4f) return;
            float lat = Mathf.Clamp((goal - pa).magnitude, Mathf.Abs(lab - lcb) + 1e-3f, (lab + lcb) * .999f);
            float acab0 = Vector3.Angle(pc - pa, pb - pa) * Mathf.Deg2Rad;
            float babc0 = Vector3.Angle(pa - pb, pc - pb) * Mathf.Deg2Rad;
            float acab1 = Mathf.Acos(Mathf.Clamp((lcb * lcb - lab * lab - lat * lat) / (-2 * lab * lat), -1, 1));
            float babc1 = Mathf.Acos(Mathf.Clamp((lat * lat - lab * lab - lcb * lcb) / (-2 * lab * lcb), -1, 1));
            var axis = Vector3.Cross(pc - pa, pb - pa);
            if (axis.sqrMagnitude < 1e-8f)
            {
                // Straight arm: bend the elbow down and back, the natural reaching pose.
                var body = animator.transform;
                axis = Vector3.Cross(pc - pa, -body.up - body.forward);
            }
            axis.Normalize();
            a.rotation = Quaternion.AngleAxis((acab1 - acab0) * Mathf.Rad2Deg, axis) * a.rotation;
            b.rotation = Quaternion.AngleAxis((babc1 - babc0) * Mathf.Rad2Deg, axis) * b.rotation;
            a.rotation = Quaternion.FromToRotation(c.position - pa, goal - pa) * a.rotation;
            a.localRotation = Quaternion.Slerp(la, a.localRotation, weight);
            b.localRotation = Quaternion.Slerp(lb, b.localRotation, weight);
        }

        void ApplyReaches(float at)
        {
            foreach (var r in reaches)
            {
                float weight = ReachWeight(r, at);
                if (weight <= 0 || !r.target) continue;
                var point = r.target.TransformPoint(r.local);
                var pelvis = hips ? hips : animator.GetBoneTransform(HumanBodyBones.Hips);
                if (pelvis && r.lean > 0)
                {
                    // Weight shift: the pelvis travels a little toward what the hand reaches for.
                    var toward = point - pelvis.position; toward.y = 0;
                    if (toward.sqrMagnitude > 1e-6f) pelvis.position += toward.normalized * r.lean * weight;
                }
                // Aim the palm, not the wrist, at the contact point.
                var palm = r.finger ? (r.finger.position - r.hand.position) * .6f : Vector3.zero;
                SolveArm(r, point - palm, weight);
            }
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
            // Timeline has already applied calibrated local keys for this absolute time.
            for (int i = 0; i < keyed.Length; i++)
            {
                var t = keyed[i].bone;
                keyed[i] = (t, t.localPosition, t.localRotation, t.localScale);
            }
            // Recompute both poses at absolute times, including on seeks and resume.
            float blend = entry.blendIn >= 0 ? Mathf.Min(entry.blendIn, (entry.end-entry.start)*.5f)
                                             : Mathf.Min(.15f, (entry.end-entry.start)*.25f);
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
            // Restore after both sides of a blend, before computing sole contact.
            foreach (var key in keyed)
            {
                key.bone.localPosition = key.position;
                key.bone.localRotation = key.rotation;
                key.bone.localScale = key.scale;
            }
            if (entry.groundFeet && hips && soles.Count == 8)
            {
                // Humanoid root height is measured on the source avatar. Anchor
                // the lowest boot to the target's authored local support plane.
                float bottom = soles.Min(s => assembly.InverseTransformPoint(s.foot.TransformPoint(s.local)).y);
                hips.position += assembly.TransformVector(Vector3.up*(floor-bottom));
            }
            ApplyReaches(at);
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
