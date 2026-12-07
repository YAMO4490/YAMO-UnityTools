using System.Collections.Generic;
using UnityEditor;
using UnityEngine;

namespace YAMO.UnityTools.Editor
{
    /// <summary>FBX material-slot preflight, shared by Asset Checker and Avatar Bake.</summary>
    public static class FbxMaterialSlotChecker
    {
        public enum IssueKind { SlotCountMismatch, MissingMesh, EmptySubMesh, NullMaterial, RepeatedMaterial }

        public sealed class Issue
        {
            public Renderer Renderer;
            public Mesh Mesh;
            public string Path;
            public int MaterialCount;
            public int SubMeshCount;
            public IssueKind Kind;
            public bool BlocksBake;
            public string Reason;
            public string Solution;

            public string Summary => $"{Path}: Materials {MaterialCount} / SubMeshes {SubMeshCount}\n{Reason}\n해결: {Solution}";
        }

        public sealed class Report
        {
            public int RendererCount;
            public readonly List<Issue> Issues = new List<Issue>();
            public bool HasErrors => Issues.Exists(issue => issue.BlocksBake);
        }

        public static Report Scan(GameObject root)
        {
            var report = new Report();
            if (root == null) return report;
            foreach (var renderer in root.GetComponentsInChildren<Renderer>(true))
            {
                // Particle, line and trail renderers do not have this mesh/material contract.
                if (!(renderer is SkinnedMeshRenderer) && !(renderer is MeshRenderer)) continue;
                report.RendererCount++;
                var mesh = GetMesh(renderer);
                var materials = renderer.sharedMaterials;
                if (mesh == null)
                {
                    Add(report, root, renderer, null, materials.Length, IssueKind.MissingMesh, false,
                        "메시가 없어 머티리얼 슬롯 대응을 검사할 수 없습니다.",
                        "sharedMesh 또는 MeshFilter의 Mesh를 지정하거나 내보내기 대상에서 제외하세요.");
                    continue;
                }

                int subMeshes = mesh.subMeshCount;
                // Extra slots intentionally redraw the last submesh (e.g. stencil hair).
                // Only missing base slots break the mesh/FBX contract.
                if (materials.Length < subMeshes)
                {
                    Add(report, root, renderer, mesh, materials.Length, IssueKind.SlotCountMismatch, true,
                        "서브메시 수보다 머티리얼 슬롯이 적어 FBX의 기본 슬롯을 원본과 대응할 수 없습니다.",
                        "각 서브메시에 대응하는 Materials 슬롯과 재질을 배정하세요. 불필요한 서브메시는 메시 편집기에서 정리한 뒤 재임포트하세요.");
                }

                for (int i = 0; i < subMeshes; i++)
                {
                    // Descriptor metadata works without enabling Read/Write or copying geometry.
                    if (mesh.GetIndexCount(i) == 0)
                        Add(report, root, renderer, mesh, materials.Length, IssueKind.EmptySubMesh, false,
                            $"SubMesh [{i}]에 면이 없습니다. FBX 임포트에서 빈 슬롯이 사라질 수 있습니다.",
                            "메시 편집기에서 빈 서브메시와 대응 재질 슬롯을 함께 정리하거나 필요한 면을 배정한 뒤 재임포트하세요.");
                }

                var firstSlots = new Dictionary<Material, int>();
                for (int i = 0; i < Mathf.Min(materials.Length, subMeshes); i++)
                {
                    var material = materials[i];
                    if (material == null)
                    {
                        Add(report, root, renderer, mesh, materials.Length, IssueKind.NullMaterial, false,
                            $"Materials [{i}]가 비어 있습니다. FBX의 기본 재질 대체/슬롯 정리로 결과가 달라질 수 있습니다.",
                            "해당 슬롯에 사용할 머티리얼 자산을 배정한 뒤 다시 검사하세요.");
                    }
                    else if (firstSlots.TryGetValue(material, out var first))
                    {
                        Add(report, root, renderer, mesh, materials.Length, IssueKind.RepeatedMaterial, false,
                            $"Materials [{first}], [{i}]가 같은 재질 '{material.name}'을 참조합니다. FBX 왕복 시 슬롯이 합쳐질 수 있습니다.",
                            "슬롯을 구분해야 한다면 별도 이름의 머티리얼 자산 사본을 배정하세요. 합쳐도 되는 영역이면 메시 편집기에서 서브메시와 슬롯을 함께 정리하세요.");
                    }
                    else firstSlots.Add(material, i);
                }
            }
            return report;
        }

        /// <summary>Creates persistent copies for repeated slots backed by distinct submeshes.</summary>
        public static int FixRepeatedMaterials(Renderer renderer)
        {
            if (renderer == null || EditorUtility.IsPersistent(renderer)) return 0;
            var mesh = GetMesh(renderer);
            if (mesh == null) return 0;
            var materials = renderer.sharedMaterials;
            var seen = new HashSet<Material>();
            var createdPaths = new List<string>();
            int count = 0;
            try
            {
                for (int i = 0; i < Mathf.Min(materials.Length, mesh.subMeshCount); i++)
                {
                    var source = materials[i];
                    if (source == null || seen.Add(source)) continue;
                    string sourcePath = AssetDatabase.GetAssetPath(source);
                    string folder = string.IsNullOrEmpty(sourcePath)
                        ? null
                        : System.IO.Path.GetDirectoryName(sourcePath)?.Replace('\\', '/');
                    if (string.IsNullOrEmpty(folder) || !AssetDatabase.IsValidFolder(folder))
                        throw new System.InvalidOperationException(
                            $"머티리얼 '{source.name}'의 원본 폴더를 찾을 수 없어 복제할 수 없습니다. 머티리얼을 자산으로 저장한 뒤 다시 시도하세요.");
                    if (!AssetDatabase.IsOpenForEdit(sourcePath))
                        throw new System.InvalidOperationException(
                            $"머티리얼 '{source.name}'의 원본 위치에 쓸 수 없어 복제할 수 없습니다: {folder}");
                    string name = source.name + "_Slot" + i;
                    foreach (char c in System.IO.Path.GetInvalidFileNameChars())
                        name = name.Replace(c, '_');
                    name = name.Replace('/', '_').Replace('\\', '_');
                    string path = AssetDatabase.GenerateUniqueAssetPath(folder + "/" + name + ".mat");
                    var copy = new Material(source) { name = System.IO.Path.GetFileNameWithoutExtension(path) };
                    AssetDatabase.CreateAsset(copy, path);
                    createdPaths.Add(path);
                    materials[i] = copy;
                    count++;
                }
                if (count == 0) return 0;
                AssetDatabase.SaveAssets();
                Undo.RecordObject(renderer, "Fix repeated material slots");
                renderer.sharedMaterials = materials;
                PrefabUtility.RecordPrefabInstancePropertyModifications(renderer);
                EditorUtility.SetDirty(renderer);
                if (renderer.gameObject.scene.IsValid())
                    UnityEditor.SceneManagement.EditorSceneManager.MarkSceneDirty(renderer.gameObject.scene);
                return count;
            }
            catch
            {
                foreach (string path in createdPaths) AssetDatabase.DeleteAsset(path);
                throw;
            }
        }

        public static Mesh GetMesh(Renderer renderer)
        {
            if (renderer is SkinnedMeshRenderer smr) return smr.sharedMesh;
            if (renderer is MeshRenderer) return renderer.GetComponent<MeshFilter>()?.sharedMesh;
            return null;
        }

        private static void Add(Report report, GameObject root, Renderer renderer, Mesh mesh,
            int materialCount, IssueKind kind, bool blocksBake, string reason, string solution)
        {
            string relative = AnimationUtility.CalculateTransformPath(renderer.transform, root.transform);
            report.Issues.Add(new Issue
            {
                Renderer = renderer,
                Mesh = mesh,
                Path = root.name + (string.IsNullOrEmpty(relative) ? "" : "/" + relative),
                MaterialCount = materialCount,
                SubMeshCount = mesh != null ? mesh.subMeshCount : 0,
                Kind = kind,
                BlocksBake = blocksBake,
                Reason = reason,
                Solution = solution,
            });
        }
    }
}
