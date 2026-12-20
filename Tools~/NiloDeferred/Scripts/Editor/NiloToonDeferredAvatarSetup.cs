#if UNITY_EDITOR && UNITY_6000_0_OR_NEWER
using System;
using System.Collections.Generic;
using System.Linq;
using NiloToon.NiloToonURP;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;

namespace Yamo.Rendering.Editor
{
    /// <summary>Scene-only adaptation of canonical Nilo data; the portable Bake exporter stays independent.</summary>
    public static class NiloToonDeferredAvatarSetup
    {
        const string CopyDepthPath = "Assets/NiloToonURP/YAMO_Custom/Rendering/CopyHairShadowDepth.shader";
        const string CopyMaskPath = "Assets/NiloToonURP/YAMO_Custom/Rendering/CopyNiloCharacterMask.shader";
        const string FrontHair = "_ApplyAlphaOverrideOnlyWhenFaceForwardIsPointingToCamera";

        [Serializable] public sealed class Report
        {
            public bool canApply, applied;
            public string summary, rendererAsset;
            public int rendererCount, stencilGroups, stencilRenderers, hairDepthRenderers, alphaHairSlots, extraSlots;
            public string[] errors = Array.Empty<string>(), warnings = Array.Empty<string>(), details = Array.Empty<string>();
        }
        sealed class Plan
        {
            public readonly Report report = new();
            public readonly List<string> errors = new(), warnings = new(), details = new();
            public readonly List<NiloToonDeferredStencilCompanion.Binding> bindings = new();
            public readonly HashSet<Material> disconnected = new();
            public readonly List<Draw> draws = new();
            public readonly Dictionary<Renderer, List<NiloToonDeferredStencilCompanion.Redraw>> depthRedraws = new();
            public readonly Dictionary<Renderer, HashSet<int>> depthSlots = new();
            public readonly Dictionary<Renderer,NiloToonDeferredStencilCompanion.Redraw[]> redraws = new();
            public readonly HashSet<Renderer> hair = new();
            public readonly Dictionary<Renderer, Material[]> sources = new();
            public UniversalRendererData renderer;
            public NiloToonAllInOneRendererFeature official;
            public NiloToonDeferredStencilCompanion existing;
        }
        sealed class Draw
        {
            public Renderer renderer;
            public Mesh mesh;
            public Material material;
            public NiloToonDeferredStencilCompanion.Redraw redraw;
            public int slot, submesh;
        }
        static bool IsReader(Material m, int compare) => Stencil(m) && Value(m, "_StencilComp") == compare && Value(m, "_StencilPass") == 0;
        static bool SameSurface(Draw a, Draw b)
        {
            if (a.mesh != b.mesh || a.submesh != b.submesh) return false;
            if (a.renderer == b.renderer) return true;
            if (a.renderer.localToWorldMatrix != b.renderer.localToWorldMatrix) return false;
            if (a.renderer is SkinnedMeshRenderer x && b.renderer is SkinnedMeshRenderer y)
                return x.rootBone == y.rootBone && x.bones.SequenceEqual(y.bones) &&
                    Enumerable.Range(0, a.mesh.blendShapeCount).All(i => Mathf.Approximately(x.GetBlendShapeWeight(i), y.GetBlendShapeWeight(i)));
            return a.renderer is MeshRenderer && b.renderer is MeshRenderer;
        }
        sealed class Group { public bool writer, reader; }

        public static string Analyze(GameObject root) => Analyze(root, null);
        public static string Analyze(GameObject root, UniversalRendererData renderer) => JsonUtility.ToJson(Build(root, renderer).report);

        public static string Apply(GameObject root) => Apply(root, null);
        public static string Apply(GameObject root, UniversalRendererData rendererData)
        {
            // Always analyze fresh. A stale UI report never authorizes stale bindings.
            var plan = Build(root, rendererData);
            if (!plan.report.canApply) return JsonUtility.ToJson(plan.report);
            Undo.IncrementCurrentGroup();
            int undo = Undo.GetCurrentGroup();
            Undo.SetCurrentGroupName("YAMO 아바타 Deferred 호환 적용");
            try
            {
                // Undo must snapshot persistent references, never transient
                // working materials which are destroyed when the adapter exits.
                if (plan.existing) plan.existing.Restore();
                foreach (var binding in plan.bindings)
                    Undo.RegisterCompleteObjectUndo(binding.renderer, "Preserve original renderer materials");
                if (plan.bindings.Count > 0)
                {
                    var c = plan.existing ? plan.existing : Undo.AddComponent<NiloToonDeferredStencilCompanion>(root);
                    Undo.RecordObject(c, "Configure canonical Nilo materials");
                    c.enabled = true;
                    c.ConfigureBindings(plan.bindings);
                    if (root.activeInHierarchy && c.WorkingMaterialCount == 0)
                        throw new InvalidOperationException("작업용 머티리얼을 구성하지 못했습니다. 원본 상태로 되돌립니다.");
                    PrefabUtility.RecordPrefabInstancePropertyModifications(c);
                    EditorUtility.SetDirty(c);
                }
                foreach (var old in root.GetComponentsInChildren<NiloToonTransparentHairDepth>(true))
                    if (old.generatedBySetup && !plan.hair.Contains(old.Target)) Undo.DestroyObjectImmediate(old);
                foreach (var renderer in plan.hair)
                {
                    var marker = renderer.GetComponent<NiloToonTransparentHairDepth>();
                    if (!marker)
                    {
                        marker = Undo.AddComponent<NiloToonTransparentHairDepth>(renderer.gameObject);
                        marker.generatedBySetup = true;
                    }
                    Undo.RecordObject(marker, "Enable Nilo hair depth");
                    if (marker.generatedBySetup)
                    {
                        marker.materialSlots = plan.depthSlots[renderer].OrderBy(i => i).ToArray();
                        marker.redrawSlots = plan.depthRedraws.TryGetValue(renderer, out var entries) ? entries.ToArray() : null;
                    }
                    if (marker.generatedBySetup) marker.enabled = true;
                    PrefabUtility.RecordPrefabInstancePropertyModifications(marker);
                    EditorUtility.SetDirty(marker);
                }
                if (plan.hair.Count > 0 || plan.bindings.Any(b => !b.keepQueue)) ConfigureRenderer(plan);
                EditorSceneManager.MarkSceneDirty(root.scene);
                Undo.CollapseUndoOperations(undo);
                plan.report.applied = true;
                plan.report.summary = $"호환 적용 완료: 스텐실 보강 {plan.report.stencilRenderers}개, 앞머리 깊이 보강 {plan.hair.Count}개, Alpha Modify 깊이 끔 {plan.report.alphaHairSlots}슬롯. 씬을 저장하세요.";
            }
            catch (Exception e)
            {
                Undo.RevertAllDownToGroup(undo);
                if (plan.existing && plan.existing.isActiveAndEnabled) plan.existing.Rebuild();
                plan.report.canApply = false;
                plan.report.summary = "적용을 중단하고 아바타 변경을 되돌렸습니다.";
                plan.report.errors = new[] { e.Message };
            }
            return JsonUtility.ToJson(plan.report);
        }

        public static string Restore(GameObject root)
        {
            var result = new Report();
            var companion = root ? root.GetComponent<NiloToonDeferredStencilCompanion>() : null;
            if (!companion || EditorUtility.IsPersistent(root) || EditorApplication.isPlayingOrWillChangePlaymode)
            {
                result.summary = "보강이 적용된 씬 아바타 루트를 선택하세요.";
                return JsonUtility.ToJson(result);
            }
            Undo.IncrementCurrentGroup();
            int group = Undo.GetCurrentGroup();
            Undo.SetCurrentGroupName("Deferred 스텐실 원본 복원");
            companion.Restore();
            foreach (var marker in root.GetComponentsInChildren<NiloToonTransparentHairDepth>(true))
                if (marker.generatedBySetup && marker.GetComponentInParent<NiloToonDeferredStencilCompanion>(true) == companion)
                    Undo.DestroyObjectImmediate(marker);
            Undo.DestroyObjectImmediate(companion);
            EditorSceneManager.MarkSceneDirty(root.scene);
            Undo.CollapseUndoOperations(group);
            result.summary = "원본 머티리얼과 스텐실 설정을 복원했습니다.";
            result.applied = true;
            return JsonUtility.ToJson(result);
        }

        static bool Nilo(Material m) => m && m.shader && m.shader.name.Contains("NiloToon") &&
            m.HasProperty("_StencilRef") && m.HasProperty("_StencilComp") && m.HasProperty("_StencilPass");
        static int Value(Material m, string name) => Mathf.RoundToInt(m.GetFloat(name));
        static bool Stencil(Material m) => Nilo(m) && Value(m, "_StencilComp") != 0 &&
            (Value(m, "_StencilComp") != 8 || Value(m, "_StencilPass") != 0);
        static bool Alpha(Material m) => Nilo(m) && m.HasProperty("_SrcBlend") && m.HasProperty("_DstBlend") &&
            Value(m, "_SrcBlend") == (int)BlendMode.SrcAlpha && Value(m, "_DstBlend") == (int)BlendMode.OneMinusSrcAlpha;
        static bool FrontName(string name)
        {
            var n = new string(name.Where(char.IsLetterOrDigit).ToArray()).ToLowerInvariant();
            return n.Contains("hairfront") || n.Contains("fronthair") || n.Contains("bangs") ||
                   n.Contains("앞머리") || n.Contains("前髪");
        }

        static bool AlphaHair(Renderer renderer, Material m)
        {
            return Alpha(m) && m.HasProperty(NiloToonDeferredStencilCompanion.DepthToggle) &&
                m.HasProperty("_UseAlphaOverrideTex") && m.GetFloat("_UseAlphaOverrideTex") > 0 &&
                m.HasProperty("_AlphaOverrideTex") && m.GetTexture("_AlphaOverrideTex") &&
                m.HasProperty("_AlphaOverrideStrength") && m.GetFloat("_AlphaOverrideStrength") > 0 &&
                (!m.HasProperty("_ForceFinalOutputAlphaEqualsOne") || m.GetFloat("_ForceFinalOutputAlphaEqualsOne") == 0) &&
                (FrontName(renderer.name) || FrontName(m.name) || FrontName(m.GetTexture("_AlphaOverrideTex").name) ||
                 (m.HasProperty(FrontHair) && m.GetFloat(FrontHair) > 0));
        }

        static Mesh MeshOf(Renderer r) => r is SkinnedMeshRenderer s ? s.sharedMesh : r.GetComponent<MeshFilter>()?.sharedMesh;
        static string PathOf(Transform t, Transform root) => t == root ? root.name : root.name + "/" + AnimationUtility.CalculateTransformPath(t, root);

        static Plan Build(GameObject root, UniversalRendererData renderer)
        {
            var p = new Plan();
            if (!root || EditorUtility.IsPersistent(root) || !root.scene.IsValid() || !root.scene.isLoaded || EditorSceneManager.IsPreviewScene(root.scene))
            { p.errors.Add("현재 씬에 있는 아바타 루트를 지정하세요. 프로젝트 에셋과 프리팹 편집 화면은 대상이 아닙니다."); return Finish(p); }
            if (EditorApplication.isPlayingOrWillChangePlaymode || EditorApplication.isCompiling)
                p.errors.Add("편집모드이며 컴파일이 끝난 상태에서 실행하세요.");
            p.existing = root.GetComponent<NiloToonDeferredStencilCompanion>();
            if (root.GetComponentsInParent<NiloToonDeferredStencilCompanion>(true).Any(c => c != p.existing) ||
                root.GetComponentsInChildren<NiloToonDeferredStencilCompanion>(true).Any(c => c != p.existing))
                p.errors.Add("다른 보강 아바타의 일부 또는 여러 보강 아바타의 부모를 지정했습니다. 하나의 아바타 루트를 지정하세요.");
            int controllers = root.GetComponentsInChildren<NiloToonPerCharacterRenderController>(true).Length;
            if (controllers > 1) p.errors.Add("NiloToon 컨트롤러가 여러 개입니다. 독립된 아바타 루트를 하나씩 적용하세요.");
            if (controllers == 0) p.warnings.Add("원본에 NiloToon 캐릭터 컨트롤러가 없습니다. 머리 방향에 따른 효과는 원본 설정도 확인해야 합니다.");
            if (!root.activeInHierarchy) p.warnings.Add("비활성 아바타입니다. 설정을 저장하고 활성화할 때 작업용 머티리얼이 생성됩니다.");

            ResolveRenderer(p, renderer);
            var groups = new Dictionary<int, Group>();
            var old = p.existing ? p.existing.Bindings : Array.Empty<NiloToonDeferredStencilCompanion.Binding>();
            foreach (var b in old)
                if (!b.renderer || !(b.renderer.transform == root.transform || b.renderer.transform.IsChildOf(root.transform)))
                    p.errors.Add("기존 보강에 유효하지 않거나 다른 아바타를 가리키는 렌더러 참조가 있습니다.");
            foreach (var r in root.GetComponentsInChildren<Renderer>(true))
            {
                var mesh = MeshOf(r);
                if (!mesh || mesh.subMeshCount == 0) continue;
                var binding = old.FirstOrDefault(b => b.renderer == r);
                var materials = binding?.sources ?? r.sharedMaterials;
                if (binding?.redraws != null && binding.redraws.Any(d => d.Entry == null))
                    p.errors.Add(r.name + ": 기존 Redrawer 항목이 변경되었습니다. 원본 복원 후 다시 검사하세요.");
                var redraws = r.GetComponents<NiloToonRendererRedrawer>().SelectMany(owner =>
                    owner.DrawList.Select((entry, index) => new NiloToonDeferredStencilCompanion.Redraw {
                        owner = owner, index = index, source = binding?.redraws?.FirstOrDefault(d => d.owner == owner && d.index == index)?.source ?? entry?.sharedMaterial
                    })).Where(d => Stencil(d.source)).ToArray();
                if (!materials.Any(Nilo) && redraws.Length == 0) continue;
                p.redraws[r] = redraws;
                p.report.rendererCount++;
                string path = PathOf(r.transform, root.transform);
                if (materials.Length < mesh.subMeshCount) p.errors.Add($"{path}: 기본 머티리얼 슬롯이 부족합니다 ({materials.Length}/{mesh.subMeshCount}).");
                if (binding != null && r.sharedMaterials.Length != materials.Length)
                    p.errors.Add($"{path}: 기존 보강 이후 슬롯 수가 바뀌어 원본 참조를 안전하게 확인할 수 없습니다.");
                p.sources[r] = materials;
                p.report.extraSlots += Mathf.Max(0, materials.Length - mesh.subMeshCount);
                var draws = materials.Select((m, i) => new Draw { renderer=r, mesh=mesh, material=m, slot=i, submesh=Mathf.Min(i, mesh.subMeshCount-1) })
                    .Concat(redraws.Select(d => new Draw { renderer=r, mesh=mesh, material=d.source, redraw=d, slot=-1, submesh=d.Entry.subMeshIndex }));
                foreach (var draw in draws)
                {
                    var m = draw.material;
                    int i = draw.slot;
                    if (draw.submesh < 0 || draw.submesh >= mesh.subMeshCount) p.errors.Add(path + ": Redrawer 서브메시 범위 오류");
                    p.draws.Add(draw);
                    if (!Stencil(m)) continue;
                    int reference = Value(m, "_StencilRef"), comp = Value(m, "_StencilComp"), pass = Value(m, "_StencilPass");
                    string where = $"{path} [{i}] {m.name}";
                    if (!groups.TryGetValue(reference, out var g)) groups[reference] = g = new Group();
                    string role;
                    if (comp == 8 && pass == 2) { g.writer = true; role = "Writer"; }
                    else if ((comp == 3 || comp == 6) && pass == 0) { g.reader = true; role = comp == 3 ? "Equal Reader" : "NotEqual Reader"; }
                    else if (comp >= 2 && comp <= 7 && pass == 0)
                    {
                        // The companion rents ascending IDs in canonical Ref order.
                        g.reader = true;
                        role = ((CompareFunction)comp).ToString() + " Reader";
                    }
                    else { role = "미지원 조합"; p.errors.Add(where + ": Always/Replace 작성자와 비교 연산/Keep 읽기 구성을 지원합니다."); }
                    p.details.Add($"{where}: {role}, Ref {reference}, Queue {m.renderQueue}" + (i >= mesh.subMeshCount ? " (추가 슬롯)" : ""));
                }
            }
            // Resolve the whole avatar before scheduling slots, redraws or depth passes.
            foreach (var pair in groups)
            {
                if (pair.Value.writer && pair.Value.reader)
                {
                    // Only connected groups are remapped. Ref 0 readers can test untouched stencil pixels.
                    if (pair.Key < 1 || pair.Key > 127)
                        p.errors.Add($"Ref {pair.Key}: 보강할 스텐실 그룹의 지원 범위는 1~127입니다.");
                    p.report.stencilGroups++;
                    continue;
                }
                string missing = pair.Value.writer ? "Reader" : "Writer";
                p.warnings.Add($"Ref {pair.Key}: {missing}가 없어 이 그룹은 원본 상태로 유지합니다.");
            }
            foreach (var d in p.draws.Where(d => Stencil(d.material)))
            {
                var g = groups[Value(d.material, "_StencilRef")];
                if (!g.writer || !g.reader) p.disconnected.Add(d.material);
            }
            p.draws.RemoveAll(d => p.disconnected.Contains(d.material));
            foreach (var r in p.draws.Where(d => Stencil(d.material)).Select(d => d.renderer).Distinct())
            {
                p.report.stencilRenderers++;
                AddBinding(p, r, p.sources[r]);
            }
            var opaqueReaders = p.draws.Where(d => IsReader(d.material, 6)).ToArray();
            foreach (var d in p.draws)
            {
                if (!Alpha(d.material)) continue;
                bool front = d.material.HasProperty(FrontHair) && d.material.GetFloat(FrontHair) > 0;
                var marker = d.renderer.GetComponent<NiloToonTransparentHairDepth>();
                bool authored = marker && !marker.generatedBySetup;
                bool paired = IsReader(d.material, 3) && opaqueReaders.Any(other =>
                    Value(other.material, "_StencilRef") == Value(d.material, "_StencilRef") &&
                    other.material.renderQueue <= d.material.renderQueue && SameSurface(d, other));
                if (!(front || paired || authored)) continue;

                p.hair.Add(d.renderer);
                if (!p.depthSlots.TryGetValue(d.renderer, out var slots))
                    p.depthSlots.Add(d.renderer, slots = new HashSet<int>());
                if (d.redraw == null) slots.Add(d.slot);
                else
                {
                    if (!p.depthRedraws.TryGetValue(d.renderer, out var entries))
                        p.depthRedraws.Add(d.renderer, entries = new List<NiloToonDeferredStencilCompanion.Redraw>());
                    entries.Add(d.redraw);
                }
                if (d.material.renderQueue <= 2500) AddBinding(p, d.renderer, p.sources[d.renderer]);
            }
            // Run after legacy detection so paired stencil and custom depth bindings retain their queue rules.
            foreach (var group in p.draws.Where(d => d.slot >= 0 && AlphaHair(d.renderer, d.material)).GroupBy(d => d.renderer))
            {
                var r = group.Key;
                var slots = new List<int>();
                foreach (var d in group)
                {
                    bool off = d.material.GetFloat(NiloToonDeferredStencilCompanion.DepthToggle) == 0;
                    p.details.Add($"{PathOf(r.transform, root.transform)} [{d.slot}] {d.material.name}: Alpha Modify · DepthOnly / DepthNormalsOnly " +
                        (off ? "이미 꺼짐" : "끄기"));
                    if (!off) slots.Add(d.slot);
                }
                if (slots.Count == 0) continue;
                var binding = p.bindings.FirstOrDefault(b => b.renderer == r);
                if (binding == null)
                {
                    if (p.sources[r].Any(m => m && !EditorUtility.IsPersistent(m)))
                        p.errors.Add(r.name + ": 원본 머티리얼 참조를 확인할 수 없습니다.");
                    binding = new NiloToonDeferredStencilCompanion.Binding { renderer = r, sources = p.sources[r], keepQueue = true };
                    p.bindings.Add(binding);
                }
                binding.alphaHairSlots = slots.ToArray();
                p.report.alphaHairSlots += slots.Count;
            }
            int available = NiloToonDeferredStencilCompanion.AvailableStencilGroupCount + (p.existing ? p.existing.StencilGroupCount : 0);
            if (p.report.stencilGroups > available) p.errors.Add($"사용 가능한 스텐실 그룹은 {available}개이며 대상은 {p.report.stencilGroups}개입니다. 다른 활성 보강 아바타를 포함해 총 7그룹까지 지원합니다.");
            var sources = p.bindings.Where(b => !b.keepQueue).SelectMany(b => b.AllSources).Where(m => m).Distinct().ToArray();
            if (sources.Length > 0)
            {
                int first = p.existing ? new SerializedObject(p.existing).FindProperty("firstQueue").intValue : 2501;
                int offset = Mathf.Max(0, first - sources.Min(m => m.renderQueue));
                if (sources.Max(m => m.renderQueue) + offset > 5000) p.errors.Add("상대 Queue 순서를 유지하면 최대 Queue 5000을 초과합니다.");
            }
            if (p.bindings.Any(b => !b.keepQueue) || p.hair.Count > 0)
            {
                foreach (var m in p.bindings.Where(b => !b.keepQueue).SelectMany(b => b.AllSources).Concat(p.hair.SelectMany(r => p.sources[r])).Where(m => !p.disconnected.Contains(m)).Where(Nilo).Distinct())
                    if (m.FindPass("NiloToonPrepassBuffer") < 0 || (p.hair.Count > 0 && m.FindPass("DepthOnly") < 0))
                        p.errors.Add(m.name + ": 현재 보강에 필요한 공식 Nilo 마스크/깊이 패스가 없습니다.");
                if (!AssetDatabase.LoadAssetAtPath<Shader>(CopyMaskPath)) p.errors.Add("YAMO 캐릭터 마스크 복사 셰이더가 없습니다.");
                if (p.hair.Count > 0 && !AssetDatabase.LoadAssetAtPath<Shader>(CopyDepthPath)) p.errors.Add("YAMO 앞머리 깊이 복사 셰이더가 없습니다.");
            }
            p.report.hairDepthRenderers = p.hair.Count;
            return Finish(p);
        }

        static void AddBinding(Plan p, Renderer r, Material[] materials)
        {
            if (p.bindings.Any(b => b.renderer == r)) return;
            if (materials.Any(m => m && !Nilo(m))) p.errors.Add(r.name + ": 스텐실 보강 렌더러에 다른 셰이더가 섞여 있습니다.");
            if (materials.Concat(p.redraws[r].Where(d => !p.disconnected.Contains(d.source)).Select(d => d.source)).Any(m => m && !EditorUtility.IsPersistent(m))) p.errors.Add(r.name + ": 저장된 원본 머티리얼을 확인할 수 없습니다. 임시 머티리얼을 원본으로 등록하지 않습니다.");
            p.bindings.Add(new NiloToonDeferredStencilCompanion.Binding {
                renderer = r, sources = materials,
                excludedSlots = Enumerable.Range(0, materials.Length).Where(i => p.disconnected.Contains(materials[i])).ToArray(),
                redraws = p.redraws[r].Where(d => !p.disconnected.Contains(d.source)).ToArray()
            });
        }

        static Plan Finish(Plan p)
        {
            p.report.errors = p.errors.Distinct().ToArray();
            p.report.warnings = p.warnings.Distinct().ToArray();
            p.report.details = p.details.ToArray();
            bool needed = p.bindings.Count > 0 || p.hair.Count > 0;
            p.report.canApply = p.errors.Count == 0 && needed;
            p.report.summary = p.errors.Count > 0 ? "적용 전에 확인할 항목이 있습니다. 변경하지 않았습니다." :
                needed ? "지원하는 원본 스텐실·앞머리 구조를 확인했습니다. 호환 적용할 수 있습니다." : "적용 가능한 스텐실 또는 반투명 앞머리 구조가 없습니다. 변경하지 않았습니다.";
            return p;
        }

        static void ResolveRenderer(Plan p, UniversalRendererData renderer)
        {
            if (!renderer)
            {
                var pipeline = GraphicsSettings.currentRenderPipeline as UniversalRenderPipelineAsset;
                if (!pipeline) { p.errors.Add("현재 URP 파이프라인을 사용하고 있지 않습니다."); return; }
                var so = new SerializedObject(pipeline);
                var list = so.FindProperty("m_RendererDataList");
                int index = so.FindProperty("m_DefaultRendererIndex")?.intValue ?? 0;
                var camera = Camera.main;
                if (camera && camera.TryGetComponent<UniversalAdditionalCameraData>(out var data))
                {
                    int selected = new SerializedObject(data).FindProperty("m_RendererIndex")?.intValue ?? -1;
                    if (selected >= 0) index = selected;
                }
                if (list != null && index >= 0 && index < list.arraySize)
                    renderer = list.GetArrayElementAtIndex(index).objectReferenceValue as UniversalRendererData;
            }
            if (!renderer)
            { p.errors.Add("현재 카메라/파이프라인의 Universal Renderer Data를 찾지 못했습니다."); return; }
            p.renderer = renderer;
            p.report.rendererAsset = AssetDatabase.GetAssetPath(renderer);
            if (string.IsNullOrEmpty(p.report.rendererAsset)) p.errors.Add("사용 렌더러를 저장된 에셋으로 확인할 수 없습니다.");
            if (renderer.rendererFeatures.Any(f => !f)) p.errors.Add("사용 렌더러에 누락된 Renderer Feature가 있습니다.");
            if (renderer.rendererFeatures.OfType<NiloToonTransparentHairDepthFeature>().Count() > 1 ||
                renderer.rendererFeatures.OfType<NiloToonCharacterMaskCompanionFeature>().Count() > 1)
                p.errors.Add("현재 렌더러에 YAMO 깊이/마스크 보강 Feature가 중복 등록돼 있습니다.");
            if (renderer.rendererFeatures.OfType<NiloToonAllInOneRendererFeature>().Count() > 1)
                p.errors.Add("현재 렌더러의 공식 NiloToon Feature가 중복 등록돼 있습니다.");
            if (renderer.renderingMode != RenderingMode.Deferred && renderer.renderingMode.ToString() != "DeferredPlus")
                p.errors.Add("현재 사용 렌더러가 Deferred/Deferred+가 아닙니다. 렌더링 방식은 자동 변경하지 않습니다.");
            p.official = renderer.rendererFeatures.OfType<NiloToonAllInOneRendererFeature>().FirstOrDefault();
            if (!p.official || !p.official.isActive) p.errors.Add("현재 렌더러의 공식 NiloToon Renderer Feature가 필요합니다.");
        }

        static void ConfigureRenderer(Plan p)
        {
            // Shared infrastructure is installed persistently. Undo concerns
            // avatar opt-in only; undoing subasset creation leaves dangling
            // renderer-feature references on Redo in Unity's asset Undo system.
            if (p.hair.Count > 0)
            {
                var depth = Feature<NiloToonTransparentHairDepthFeature>(p.renderer, "YAMO Transparent Hair Shadow Depth");
                SetReference(depth, "copyDepthShader", AssetDatabase.LoadAssetAtPath<Shader>(CopyDepthPath));
            }
            var mask = Feature<NiloToonCharacterMaskCompanionFeature>(p.renderer, "YAMO Nilo Character Mask Companion");
            SetReference(mask, "niloRendererFeature", p.official);
            SetReference(mask, "copyMaskShader", AssetDatabase.LoadAssetAtPath<Shader>(CopyMaskPath));
            var so = new SerializedObject(p.renderer);
            so.Update();
            var map = so.FindProperty("m_RendererFeatureMap");
            map.arraySize = p.renderer.rendererFeatures.Count;
            for (int i = 0; i < map.arraySize; i++)
            {
                AssetDatabase.TryGetGUIDAndLocalFileIdentifier(p.renderer.rendererFeatures[i], out string _, out long id);
                map.GetArrayElementAtIndex(i).longValue = id;
            }
            so.ApplyModifiedPropertiesWithoutUndo();
            p.renderer.SetDirty();
            EditorUtility.SetDirty(p.renderer);
            AssetDatabase.SaveAssetIfDirty(p.renderer);
        }

        static T Feature<T>(UniversalRendererData renderer, string name) where T : ScriptableRendererFeature
        {
            var matches = renderer.rendererFeatures.OfType<T>().ToArray();
            if (matches.Length > 1) throw new InvalidOperationException(typeof(T).Name + "가 중복 등록돼 있습니다. 중복을 확인하세요.");
            var f = matches.FirstOrDefault();
            if (!f)
            {
                f = ScriptableObject.CreateInstance<T>(); f.name = name;
                AssetDatabase.AddObjectToAsset(f, renderer);
                renderer.rendererFeatures.Add(f);
            }
            f.SetActive(true);
            EditorUtility.SetDirty(f);
            return f;
        }
        static void SetReference(ScriptableRendererFeature feature, string property, UnityEngine.Object value)
        {
            var so = new SerializedObject(feature);
            so.FindProperty(property).objectReferenceValue = value;
            so.ApplyModifiedPropertiesWithoutUndo();
            EditorUtility.SetDirty(feature);
            feature.Create();
        }
    }
}
#endif
