using System.Collections.Generic;
using NiloToon.NiloToonURP;
using UnityEngine;
using UnityEngine.Experimental.Rendering;
using UnityEngine.Rendering;
using UnityEngine.Rendering.RenderGraphModule;
using UnityEngine.Rendering.Universal;

namespace Yamo.Rendering
{
    /// <summary>
    /// Adds opted-in, late-queue NiloToon geometry to the official prepass mask.
    /// Copies the existing mask/depth first, preserving other characters and fur.
    /// Neither the camera's raster depth nor its sampled hair-shadow depth changes.
    /// </summary>
    [DisallowMultipleRendererFeature("NiloToon Character Mask Companion")]
    public sealed class NiloToonCharacterMaskCompanionFeature : ScriptableRendererFeature
    {
        [SerializeField] NiloToonAllInOneRendererFeature niloRendererFeature;
        [SerializeField] Shader copyMaskShader;
        Material copyMask;
        MaskPass pass;
        public int LastDrawCount => pass?.LastDrawCount ?? 0;

        public override void Create()
        {
            pass?.Dispose();
            pass = new MaskPass();
        }

        public override void AddRenderPasses(ScriptableRenderer renderer, ref RenderingData renderingData)
        {
            var data = renderingData.cameraData;
            if (data.camera.cameraType != CameraType.Game && data.camera.cameraType != CameraType.SceneView) return;
            if (!data.postProcessEnabled || !copyMaskShader || !niloRendererFeature || !niloRendererFeature.isActive) return;
            if (NiloToonDeferredStencilCompanion.Active.Count == 0 && NiloToonTransparentHairDepth.Active.Count == 0) return;
            // These conditions guarantee the official feature generated both globals
            // for this camera. Never read globals left over from a previous camera.
            var stack = VolumeManager.instance.stack;
            var bloom = stack.GetComponent<NiloToonBloomVolume>();
            var tone = stack.GetComponent<NiloToonTonemappingVolume>();
            if (!(tone != null && tone.IsActive()) &&
                !(bloom != null && bloom.IsActive() && niloRendererFeature.settings.uberPostProcessSettings.allowRenderNiloToonBloom)) return;
            if (!copyMask) copyMask = CoreUtils.CreateEngineMaterial(copyMaskShader);
            pass.copyMask = copyMask;
            renderer.EnqueuePass(pass);
        }

        protected override void Dispose(bool disposing)
        {
            pass?.Dispose();
            CoreUtils.Destroy(copyMask);
        }

        sealed class MaskPass : ScriptableRenderPass
        {
            static readonly int Mask = Shader.PropertyToID("_NiloToonPrepassBufferTex");
            static readonly int MaskDepth = Shader.PropertyToID("_NiloToonPrepassBufferDepthTex");
            static readonly int CameraDepth = Shader.PropertyToID("_CameraDepthTexture");
            readonly Dictionary<Material, Material> copies = new();
            readonly HashSet<Renderer> renderers = new();
            readonly HashSet<Material> used = new();
            readonly List<Material> stale = new();
            readonly List<Material> materials = new();
            readonly List<Draw> draws = new();
            public Material copyMask;
            public int LastDrawCount { get; private set; }
            struct Draw { public Renderer renderer; public Material material; public int submesh; public int pass; public int queue; }
            sealed class Data { public Material copy; public Draw[] draws; }

            public MaskPass()
            {
                // Complete the data buffer before NiloToon's Bloom/Tonemapping.
                // The official early mask remains available to earlier effects.
                renderPassEvent = RenderPassEvent.AfterRenderingTransparents;
            }

            public void Dispose()
            {
                foreach (var m in copies.Values) CoreUtils.Destroy(m);
                copies.Clear();
            }

            void AddDraw(Renderer r, int submesh, Material source)
            {
                if (!source || source.renderQueue <= 2500 || !source.GetShaderPassEnabled("NiloToonPrepassBuffer")) return;
                int p = source.FindPass("NiloToonPrepassBuffer");
                if (p < 0) return;
                if (!copies.TryGetValue(source, out var m) || !m)
                    copies[source] = m = new Material(source) { hideFlags = HideFlags.HideAndDontSave, name = source.name + " [YAMO mask only]" };
                // Keep runtime Nilo character IDs, alpha clipping, masks,
                // deformation and dissolve in sync with the visible material.
                m.CopyPropertiesFromMaterial(source);
                // Data coverage must not inherit eyebrow stencil holes.
                if (m.HasProperty("_StencilComp")) m.SetFloat("_StencilComp", (float)CompareFunction.Always);
                if (m.HasProperty("_StencilPass")) m.SetFloat("_StencilPass", (float)StencilOp.Keep);
                used.Add(source);
                draws.Add(new Draw { renderer = r, material = m, submesh = submesh, pass = p, queue = source.renderQueue });
            }

            void Collect(Camera camera)
            {
                renderers.Clear(); used.Clear(); draws.Clear();
                foreach (var c in NiloToonDeferredStencilCompanion.Active)
                    if (c && c.isActiveAndEnabled && c.WorkingMaterialCount > 0)
                        foreach (var b in c.Bindings) if (b.renderer) renderers.Add(b.renderer);
                foreach (var marker in NiloToonTransparentHairDepth.Active)
                    if (marker && marker.isActiveAndEnabled && marker.Target) renderers.Add(marker.Target);
                var planes = GeometryUtility.CalculateFrustumPlanes(camera);
                foreach (var r in renderers)
                {
                    if (!r || !r.enabled || r.forceRenderingOff || !r.gameObject.activeInHierarchy ||
                        (camera.cullingMask & (1 << r.gameObject.layer)) == 0 || !GeometryUtility.TestPlanesAABB(planes, r.bounds)) continue;
                    int count = r is SkinnedMeshRenderer skinned && skinned.sharedMesh ? skinned.sharedMesh.subMeshCount :
                        r.GetComponent<MeshFilter>()?.sharedMesh?.subMeshCount ?? 0;
                    if (count == 0) continue;
                    materials.Clear(); r.GetSharedMaterials(materials);
                    for (int i = 0; i < materials.Count; i++)
                    {
                        var source = materials[i];
                        AddDraw(r, Mathf.Min(i, count - 1), source);
                    }
                }
                foreach (var companion in NiloToonDeferredStencilCompanion.Active)
                {
                    if (!companion || companion.WorkingMaterialCount == 0) continue;
                    foreach (var binding in companion.Bindings)
                    {
                        var r = binding.renderer;
                        if (!r || !r.gameObject.activeInHierarchy || (camera.cullingMask & (1 << r.gameObject.layer)) == 0 ||
                            !GeometryUtility.TestPlanesAABB(planes, r.bounds)) continue;
                        foreach (var redraw in binding.redraws ?? System.Array.Empty<NiloToonDeferredStencilCompanion.Redraw>())
                            if (redraw.IsDrawing(r))
                                AddDraw(r, redraw.Entry.subMeshIndex, redraw.Entry.ActualMaterialUsedForRendering);
                    }
                }
                stale.Clear();
                foreach (var pair in copies) if (!used.Contains(pair.Key)) { CoreUtils.Destroy(pair.Value); stale.Add(pair.Key); }
                foreach (var key in stale) copies.Remove(key);
                draws.Sort((a, b) => a.queue.CompareTo(b.queue));
                LastDrawCount = draws.Count;
            }

            public override void RecordRenderGraph(RenderGraph graph, ContextContainer frameData)
            {
                var cameraData = frameData.Get<UniversalCameraData>();
                Collect(cameraData.camera);
                if (draws.Count == 0) return;
                var desc = cameraData.cameraTargetDescriptor;
                desc.graphicsFormat = GraphicsFormat.R8G8B8A8_UNorm;
                desc.depthStencilFormat = GraphicsFormat.None;
                desc.msaaSamples = 1; desc.bindMS = false;
                var color = UniversalRenderer.CreateRenderGraphTexture(graph, desc, "YAMO completed Nilo character mask", false);
                desc.graphicsFormat = GraphicsFormat.None;
                desc.depthStencilFormat = cameraData.cameraTargetDescriptor.depthStencilFormat;
                var depth = UniversalRenderer.CreateRenderGraphTexture(graph, desc, "YAMO completed Nilo mask depth", false);
                using var builder = graph.AddRasterRenderPass<Data>("YAMO: complete late Nilo character mask", out var data);
                data.copy = copyMask; data.draws = draws.ToArray();
                // Explicit dependencies also keep the original/fur masks alive
                // while the full-screen copy samples their previous global values.
                builder.UseGlobalTexture(Mask);
                builder.UseGlobalTexture(MaskDepth);
                builder.UseGlobalTexture(CameraDepth);
                builder.SetRenderAttachment(color, 0, AccessFlags.Write);
                builder.SetRenderAttachmentDepth(depth, AccessFlags.Write);
                builder.AllowGlobalStateModification(true);
                builder.SetGlobalTextureAfterPass(color, Mask);
                builder.SetGlobalTextureAfterPass(depth, MaskDepth);
                builder.SetRenderFunc(static (Data d, RasterGraphContext context) =>
                {
                    context.cmd.DrawProcedural(Matrix4x4.identity, d.copy, 0, MeshTopology.Triangles, 3, 1);
                    foreach (var draw in d.draws)
                        if (draw.renderer && draw.material) context.cmd.DrawRenderer(draw.renderer, draw.material, draw.submesh, draw.pass);
                });
            }
        }
    }
}
