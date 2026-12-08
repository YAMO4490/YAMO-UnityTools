using System.Linq;
using NUnit.Framework;
using UnityEditor;
using UnityEngine;
using UnityEngine.Animations;

namespace YAMO.UnityTools.Editor.Tests
{
    public class ConstraintDetectorTests
    {
        private GameObject root;
        private GameObject external;
        [SetUp] public void SetUp() { root = new GameObject("Avatar"); external = new GameObject("External"); }
        [TearDown] public void TearDown() { Object.DestroyImmediate(root); Object.DestroyImmediate(external); }

        [Test]
        public void FindsAllSixKindsIncludingDisabledAndInactiveChildren()
        {
            var child = new GameObject("Accessory"); child.transform.SetParent(root.transform, false);
            child.AddComponent<ParentConstraint>().enabled = false;
            child.AddComponent<PositionConstraint>(); child.AddComponent<RotationConstraint>();
            child.AddComponent<ScaleConstraint>(); child.AddComponent<AimConstraint>(); child.AddComponent<LookAtConstraint>();
            child.SetActive(false);
            var report = ConstraintDetector.Scan(root);
            Assert.That(report.ObjectCount, Is.EqualTo(2));
            Assert.That(report.Entries.Count, Is.EqualTo(6));
            Assert.That(report.Entries.All(e => !e.ActiveInHierarchy), Is.True);
            Assert.That(report.Entries.Single(e => e.Component is ParentConstraint).Enabled, Is.False);
            Assert.That(report.Entries.All(e => e.Path == "Avatar/Accessory"), Is.True);
        }

        [Test]
        public void ReportsSourcesOffsetsAndExternalReferencesWithoutMutatingComponent()
        {
            var child = new GameObject("Ribbon"); child.transform.SetParent(root.transform, false);
            var constraint = child.AddComponent<ParentConstraint>();
            constraint.AddSource(new ConstraintSource { sourceTransform = root.transform, weight = 0.4f });
            constraint.AddSource(new ConstraintSource { sourceTransform = external.transform, weight = 0.6f });
            constraint.AddSource(new ConstraintSource { sourceTransform = null, weight = 0 });
            constraint.SetTranslationOffset(0, new Vector3(0.01f, 0.02f, 0.03f));
            constraint.SetRotationOffset(0, new Vector3(12, 23, 34));
            constraint.weight = 0.75f; constraint.locked = true;
            string before = EditorJsonUtility.ToJson(constraint);
            string transformBefore = EditorJsonUtility.ToJson(child.transform);
            var entry = ConstraintDetector.Scan(root).Entries.Single();
            Assert.That(entry.Sources.Count, Is.EqualTo(3));
            Assert.That(entry.Sources[0].OutsideRoot, Is.False);
            Assert.That(entry.Sources[1].OutsideRoot, Is.True);
            Assert.That(entry.Sources[2].Transform, Is.Null);
            Assert.That(entry.Sources[0].TranslationOffset, Is.EqualTo(new Vector3(0.01f, 0.02f, 0.03f)));
            Assert.That(entry.Sources[0].RotationOffset, Is.EqualTo(new Vector3(12, 23, 34)));
            Assert.That(entry.Weight, Is.EqualTo(0.75f)); Assert.That(entry.Locked, Is.True);
            Assert.That(EditorJsonUtility.ToJson(constraint), Is.EqualTo(before));
            Assert.That(EditorJsonUtility.ToJson(child.transform), Is.EqualTo(transformBefore));
        }

        [Test]
        public void NullAndEmptyRootsReturnEmptyReports()
        {
            Assert.That(ConstraintDetector.Scan(null).Entries, Is.Empty);
            var report = ConstraintDetector.Scan(root);
            Assert.That(report.ObjectCount, Is.EqualTo(1)); Assert.That(report.Entries, Is.Empty);
        }
    }
}
