using System;
using System.Collections.Generic;
using System.Linq;
using NUnit.Framework;
using UnityEngine;
using Object = UnityEngine.Object;

namespace YAMO.UnityTools.Editor.Tests
{
    public class AvatarBakeMaterialSlotsTests
    {
        GameObject source, target;
        Mesh mesh;
        Material a, b;
        [SetUp] public void SetUp()
        {
            source = new GameObject("Original");
            target = new GameObject("Imported");
            mesh = new Mesh();
            mesh.vertices = new[] { Vector3.zero, Vector3.right, Vector3.up };
            mesh.triangles = new[] { 0, 1, 2 };
            a = new Material(Shader.Find("Hidden/InternalErrorShader")) { name = "Base" };
            b = new Material(a) { name = "StencilOverlay" };
        }
        [TearDown] public void TearDown()
        {
            Object.DestroyImmediate(source); Object.DestroyImmediate(target);
            Object.DestroyImmediate(mesh); Object.DestroyImmediate(a); Object.DestroyImmediate(b);
        }
        Renderer Add(GameObject root, bool skinned, Material[] materials)
        {
            Renderer renderer;
            if (skinned) { var r = root.AddComponent<SkinnedMeshRenderer>(); r.sharedMesh = mesh; renderer = r; }
            else { root.AddComponent<MeshFilter>().sharedMesh = mesh; renderer = root.AddComponent<MeshRenderer>(); }
            renderer.sharedMaterials = materials; return renderer;
        }
        [TestCase(true)] [TestCase(false)]
        public void ExportBaseAndRestoreMultipleOrderedOverlaySlotsWithoutTouchingGeometry(bool skinned)
        {
            var full = new[] { a, b, a, null, b };
            var original = Add(source, skinned, full);
            var imported = Add(target, skinned, AvatarBakeMaterialSlots.GetBaseMaterials(original));
            Assert.That(imported.sharedMaterials, Is.EqualTo(new[] { a }));
            var map = new Dictionary<Transform, Transform> { { source.transform, target.transform } };
            Assert.That(AvatarBakeMaterialSlots.RestoreOverlays(source, map, null), Is.EqualTo(4));
            Assert.That(imported.sharedMaterials, Is.EqualTo(full));
            Assert.That(original.sharedMaterials, Is.EqualTo(full));
            Assert.That(FbxMaterialSlotChecker.GetMesh(imported), Is.SameAs(mesh));
            Assert.That(mesh.subMeshCount, Is.EqualTo(1));
            Assert.That(mesh.GetIndexCount(0), Is.EqualTo(3));
            Assert.That(FbxMaterialSlotChecker.Scan(source).Issues, Is.Empty,
                "Null/repeated overlay slots are intentional extra draws, not base-slot warnings.");
        }
        [Test] public void MissingBaseSlotIsNeverSilentlyPadded()
        {
            mesh.subMeshCount = 2; mesh.SetTriangles(new[] { 0, 1, 2 }, 1);
            var original = Add(source, true, new[] { a });
            Assert.Throws<InvalidOperationException>(() => AvatarBakeMaterialSlots.GetBaseMaterials(original));
            Assert.That(FbxMaterialSlotChecker.Scan(source).HasErrors, Is.True);
        }
        [Test] public void ChangedImportedSubmeshLayoutFailsInsteadOfGuessing()
        {
            Add(source, true, new[] { a, b });
            var imported = Add(target, true, new[] { a });
            var changed = Object.Instantiate(mesh);
            try
            {
                changed.subMeshCount = 2;
                changed.SetTriangles(new[] { 0, 1, 2 }, 1);
                ((SkinnedMeshRenderer)imported).sharedMesh = changed;
                var map = new Dictionary<Transform, Transform> { { source.transform, target.transform } };
                Assert.Throws<InvalidOperationException>(() => AvatarBakeMaterialSlots.RestoreOverlays(source, map, null));
                Assert.That(imported.sharedMaterials, Is.EqualTo(new[] { a }));
            }
            finally { Object.DestroyImmediate(changed); }
        }
        [Test] public void UnsavedOverlayMaterialIsRejectedBeforeOutputWrites()
        {
            Add(source, true, new[] { a, b });
            var errors = new List<string>();
            Assert.That(AvatarBakeMaterialSlots.ValidateOverlayAssets(source, errors.Add), Is.False);
            Assert.That(errors.Single(), Does.Contain("saved material asset"));
            Assert.That(source.GetComponent<Renderer>().sharedMaterials, Is.EqualTo(new[] { a, b }));
        }
    }
}
