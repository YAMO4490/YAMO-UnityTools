using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.Animations;

namespace YAMO.UnityTools.Editor
{
    /// <summary>Explicit, read-only snapshot. Never evaluates, enables, reparents or transfers constraints.</summary>
    public static class ConstraintDetector
    {
        public sealed class Source
        {
            public Transform Transform;
            public float Weight;
            public bool OutsideRoot;
            public bool HasOffsets;
            public Vector3 TranslationOffset;
            public Vector3 RotationOffset;
        }

        public sealed class Entry
        {
            public Component Component;
            public string Path;
            public string TypeName;
            public bool Enabled;
            public bool ActiveInHierarchy;
            public bool IsUnityConstraint;
            public bool ConstraintActive;
            public bool Locked;
            public float Weight;
            public readonly List<Source> Sources = new List<Source>();
        }

        public sealed class Report
        {
            public GameObject Root;
            public int ObjectCount;
            public readonly List<Entry> Entries = new List<Entry>();
        }

        public static Report Scan(GameObject root)
        {
            var report = new Report { Root = root };
            if (root == null) return report;
            foreach (var transform in root.GetComponentsInChildren<Transform>(true))
            {
                report.ObjectCount++;
                foreach (var component in transform.GetComponents<Component>())
                {
                    if (component == null) continue;
                    var constraint = component as IConstraint;
                    var type = component.GetType();
                    // Optional SDK detection without a compile-time dependency on VRChat.
                    bool isVrc = type.Namespace != null &&
                        type.Namespace.StartsWith("VRC.SDK3.Dynamics.Constraint", StringComparison.Ordinal) &&
                        type.Name.EndsWith("Constraint", StringComparison.Ordinal);
                    if (constraint == null && !isVrc) continue;
                    var entry = new Entry
                    {
                        Component = component,
                        Path = GetPath(transform, root.transform),
                        TypeName = type.Name,
                        Enabled = !(component is Behaviour behaviour) || behaviour.enabled,
                        ActiveInHierarchy = component.gameObject.activeInHierarchy,
                        IsUnityConstraint = constraint != null,
                    };
                    if (constraint != null)
                    {
                        entry.ConstraintActive = constraint.constraintActive;
                        entry.Locked = constraint.locked;
                        entry.Weight = constraint.weight;
                        for (int i = 0; i < constraint.sourceCount; i++)
                        {
                            var source = constraint.GetSource(i);
                            var item = new Source
                            {
                                Transform = source.sourceTransform,
                                Weight = source.weight,
                                OutsideRoot = source.sourceTransform != null &&
                                    source.sourceTransform != root.transform &&
                                    !source.sourceTransform.IsChildOf(root.transform),
                            };
                            if (component is ParentConstraint parent)
                            {
                                item.HasOffsets = true;
                                item.TranslationOffset = parent.GetTranslationOffset(i);
                                item.RotationOffset = parent.GetRotationOffset(i);
                            }
                            entry.Sources.Add(item);
                        }
                    }
                    report.Entries.Add(entry);
                }
            }
            return report;
        }

        private static string GetPath(Transform transform, Transform root)
        {
            var names = new List<string>();
            while (transform != null)
            {
                names.Add(transform.name);
                if (transform == root) break;
                transform = transform.parent;
            }
            names.Reverse();
            return string.Join("/", names);
        }
    }
}
