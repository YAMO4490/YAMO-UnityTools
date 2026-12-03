using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;

namespace YAMO.UnityTools.Editor
{
    internal sealed class StencilBackupReport
    {
        readonly StringBuilder slots = new StringBuilder();
        readonly List<Material> originals = new List<Material>();
        readonly string title;
        readonly string source;
        readonly DateTimeOffset captured = DateTimeOffset.Now;

        public StencilBackupReport(GameObject root, Renderer[] renderers)
        {
            title = root.name;
            source = AssetDatabase.Contains(root) ? AssetDatabase.GetAssetPath(root) : root.scene.path;
            foreach (var renderer in renderers)
            {
                string node = root.name + "/" + AnimationUtility.CalculateTransformPath(renderer.transform, root.transform);
                Mesh mesh = renderer is SkinnedMeshRenderer skinned ? skinned.sharedMesh : renderer.GetComponent<MeshFilter>()?.sharedMesh;
                Material[] materials = renderer.sharedMaterials;
                for (int i = 0; i < materials.Length; i++)
                    Add(node, renderer, "슬롯 " + i, mesh && mesh.subMeshCount > 0 ? Math.Min(i, mesh.subMeshCount - 1) : -1, mesh, materials[i]);

                foreach (var component in renderer.GetComponents<MonoBehaviour>())
                {
                    if (!component || component.GetType().FullName != "NiloToon.NiloToonURP.NiloToonRendererRedrawer") continue;
                    var list = new SerializedObject(component).FindProperty("DrawList");
                    if (list == null || !list.isArray) continue;
                    for (int i = 0; i < list.arraySize; i++)
                    {
                        var item = list.GetArrayElementAtIndex(i);
                        var material = item.FindPropertyRelative("sharedMaterial") ?? item.FindPropertyRelative("material");
                        bool active = component.enabled && (item.FindPropertyRelative("enabled")?.boolValue ?? true);
                        Add(node, renderer, "Redrawer " + i + (active ? " ON" : " OFF"),
                            item.FindPropertyRelative("subMeshIndex")?.intValue ?? -1, mesh,
                            material?.objectReferenceValue as Material);
                    }
                }
            }
        }

        static string Cell(string s) => (s ?? "").Replace("|", "\\|").Replace("\r", " ").Replace("\n", " ");
        static string Number(float value) => value.ToString("R", CultureInfo.InvariantCulture);

        static string AssetId(UnityEngine.Object asset)
        {
            if (!asset) return "없음";
            if (AssetDatabase.TryGetGUIDAndLocalFileIdentifier(asset, out string guid, out long id) && !string.IsNullOrEmpty(AssetDatabase.GetAssetPath(asset)))
                return Cell(AssetDatabase.GetAssetPath(asset)) + " · " + guid + " / " + id;
            return Cell(asset.name) + " (저장 경로 없음)";
        }

        void Add(string node, Renderer r, string draw, int submesh, Mesh mesh, Material material)
        {
            if (material && !originals.Contains(material)) originals.Add(material);
            slots.AppendLine($"| {Cell(node)} | {r.GetType().Name} / {(r.enabled ? "ON" : "OFF")} / {(r.gameObject.activeInHierarchy ? "활성" : "비활성")} | {Cell(draw)} | {Cell(mesh ? mesh.name : "—")} / {submesh} | {(material ? "#" + (originals.IndexOf(material) + 1) + " " + Cell(material.name) : "빈 슬롯")} |");
        }

        public void Write(string folder, Dictionary<Material, Material> copies)
        {
            var body = new StringBuilder();
            body.AppendLine("# 머티리얼 스텐실 백업 — " + Cell(title));
            body.AppendLine().AppendLine($"복사 직전 · {captured:yyyy-MM-dd HH:mm:ss zzz} · Unity {Application.unityVersion} · {Cell(source)}");
            body.AppendLine().AppendLine("복구 시 원본 경로 또는 GUID와 local file ID로 머티리얼을 찾고, 슬롯·그리기 순서와 아래 값을 대조하세요. Deferred 호환 버튼은 현재 아바타를 직접 검사합니다.");
            body.AppendLine().AppendLine("| 오브젝트 | 렌더러 / 표시 / 계층 | 그리기 | 메시 / 서브메시 | 원본 머티리얼 |");
            body.AppendLine("|---|---|---|---|---|").Append(slots);
            for (int i = 0; i < originals.Count; i++)
            {
                Material m = originals[i];
                body.AppendLine().AppendLine($"## #{i + 1} {Cell(m.name)}").AppendLine();
                body.AppendLine("- 원본: " + AssetId(m));
                body.AppendLine("- 사본: " + (copies.TryGetValue(m, out var copy) ? AssetId(copy) : "슬롯 복사 대상 밖의 참조"));
                body.AppendLine($"- 셰이더: {Cell(m.shader ? m.shader.name : "누락")} · Render Queue: {m.renderQueue} · RenderType: {Cell(m.GetTag("RenderType", false, "—"))}");
                if (!m.shader) continue;
                var shader = m.shader;
                bool hasStencil = false;
                for (int p = 0; p < shader.GetPropertyCount(); p++)
                {
                    string key = shader.GetPropertyName(p);
                    bool stencil = key.IndexOf("stencil", StringComparison.OrdinalIgnoreCase) >= 0;
                    if (!stencil && key != "_SrcBlend" && key != "_DstBlend" && key != "_ZWrite" && key != "_ZTest" &&
                        key != "_ColorMask" && key != "_Cull" && key != "_AlphaClip" && key != "_BaseColor") continue;
                    var type = shader.GetPropertyType(p);
                    if (type == ShaderPropertyType.Color && key == "_BaseColor")
                        body.AppendLine("- _BaseColor.a: " + Number(m.GetColor(key).a));
                    else if (type == ShaderPropertyType.Float || type == ShaderPropertyType.Range || type == ShaderPropertyType.Int)
                    {
                        float value = type == ShaderPropertyType.Int ? m.GetInteger(key) : m.GetFloat(key);
                        string meaning = key.EndsWith("Comp") || key == "_ZTest" ? Enum.GetName(typeof(CompareFunction), (int)value) :
                            stencil && (key.EndsWith("Pass") || key.EndsWith("Fail")) ? Enum.GetName(typeof(StencilOp), (int)value) : null;
                        body.AppendLine("- " + key + ": " + Number(value) + (meaning == null ? "" : " (" + meaning + ")"));
                        hasStencil |= stencil;
                    }
                }
                if (!hasStencil) body.AppendLine("- 머티리얼에 노출된 스텐실 수치 속성 없음");
            }
            string path = AssetDatabase.GenerateUniqueAssetPath(folder.TrimEnd('/', '\\') + "/YAMO_StencilBackup_" + captured.ToString("yyyyMMdd_HHmmss_fff", CultureInfo.InvariantCulture) + ".md");
            File.WriteAllText(path, body.ToString(), new UTF8Encoding(false));
            AssetDatabase.ImportAsset(path);
        }
    }
}
