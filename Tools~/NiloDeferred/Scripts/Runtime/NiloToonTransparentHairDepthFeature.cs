using System.Collections.Generic;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.RenderGraphModule;
using UnityEngine.Rendering.Universal;

namespace Yamo.Rendering
{
    /// <summary>
    /// Copies sampled opaque depth and adds opted-in transparent hair using the
    /// installed NiloToon DepthOnly pass. Never modifies active raster depth, so
    /// opaque faces remain drawable underneath alpha-blended hair.
    /// </summary>
    public sealed class NiloToonTransparentHairDepthFeature : ScriptableRendererFeature
    {
        [SerializeField] Shader copyDepthShader;
        Material copyDepth;
        HairDepthPass pass;
        public override void Create() => pass = new HairDepthPass();
        public override void AddRenderPasses(ScriptableRenderer renderer, ref RenderingData renderingData)
        {
            var camera = renderingData.cameraData.camera;
            if (camera.cameraType != CameraType.Game && camera.cameraType != CameraType.SceneView) return;
            if (!copyDepthShader || NiloToonTransparentHairDepth.Active.Count == 0) return;
            if (!copyDepth) copyDepth = CoreUtils.CreateEngineMaterial(copyDepthShader);
            pass.copy = copyDepth;
            renderer.EnqueuePass(pass);
        }
        protected override void Dispose(bool disposing) => CoreUtils.Destroy(copyDepth);

        sealed class HairDepthPass : ScriptableRenderPass
        {
            public Material copy;
            static readonly int InputDepth = Shader.PropertyToID("_YamoHairOriginalDepth");
            static readonly int CameraDepth = Shader.PropertyToID("_CameraDepthTexture");
            struct Draw { public Renderer renderer; public Material material; public int submesh; public int pass; }
            sealed class Data { public TextureHandle source; public Material copy; public Draw[] draws; }
            public HairDepthPass()
            {
                renderPassEvent = (RenderPassEvent)((int)RenderPassEvent.BeforeRenderingOpaques - 1);
                ConfigureInput(ScriptableRenderPassInput.Depth);
            }
            public override void RecordRenderGraph(RenderGraph graph, ContextContainer frameData)
            {
                var resource = frameData.Get<UniversalResourceData>();
                var camera = frameData.Get<UniversalCameraData>().camera;
                if (!resource.cameraDepthTexture.IsValid()) return;
                var draws = new List<Draw>();
                foreach (var marker in NiloToonTransparentHairDepth.Active)
                {
                    if (!marker || !marker.isActiveAndEnabled) continue;
                    var r = marker.Target;
                    if (!r || !r.enabled || r.forceRenderingOff || !r.gameObject.activeInHierarchy || (camera.cullingMask & (1 << r.gameObject.layer)) == 0) continue;
                    var materials = r.sharedMaterials;
                    int submeshes = r is SkinnedMeshRenderer skinned && skinned.sharedMesh ? skinned.sharedMesh.subMeshCount : r.GetComponent<MeshFilter>()?.sharedMesh?.subMeshCount ?? 0;
                    for (int i = 0; i < materials.Length; i++)
                    {
                        if (marker.generatedBySetup && marker.materialSlots != null &&
                            System.Array.IndexOf(marker.materialSlots, i) < 0) continue;
                        var m = materials[i];
                        if (!m || !m.shader.name.Contains("NiloToon") || m.renderQueue <= 2500) continue;
                        m = NiloToonDeferredStencilCompanion.ShadowSource(m);
                        int p = m.FindPass("DepthOnly");
                        if (p >= 0 && submeshes > 0) draws.Add(new Draw { renderer = r, material = m, submesh = Mathf.Min(i, submeshes - 1), pass = p });
                    }
                    foreach (var redraw in marker.redrawSlots ?? System.Array.Empty<NiloToonDeferredStencilCompanion.Redraw>())
                    {
                        if (!redraw.IsDrawing(r)) continue;
                        var entry = redraw.Entry;
                        var m = entry.ActualMaterialUsedForRendering;
                        int pass = m ? m.FindPass("DepthOnly") : -1;
                        if (pass >= 0 && entry.subMeshIndex >= 0 && entry.subMeshIndex < submeshes)
                            draws.Add(new Draw { renderer = r, material = m, submesh = entry.subMeshIndex, pass = pass });
                    }
                }
                if (draws.Count == 0) return;
                var cameraData = frameData.Get<UniversalCameraData>();
                var descriptor = cameraData.cameraTargetDescriptor;
                descriptor.graphicsFormat = UnityEngine.Experimental.Rendering.GraphicsFormat.None;
                descriptor.depthStencilFormat = UnityEngine.Experimental.Rendering.GraphicsFormat.D32_SFloat;
                descriptor.msaaSamples = 1;
                descriptor.bindMS = false;
                var depth = UniversalRenderer.CreateRenderGraphTexture(graph, descriptor, "YAMO transparent hair sampled depth", false);
                using var builder = graph.AddRasterRenderPass<Data>("YAMO: transparent hair shadow depth", out var data);
                data.source = resource.cameraDepthTexture; data.copy = copy; data.draws = draws.ToArray();
                builder.UseTexture(data.source, AccessFlags.Read);
                builder.SetRenderAttachmentDepth(depth, AccessFlags.Write);
                builder.AllowGlobalStateModification(true);
                builder.SetGlobalTextureAfterPass(depth, CameraDepth);
                builder.SetRenderFunc(static (Data d, RasterGraphContext context) =>
                {
                    context.cmd.SetGlobalTexture(InputDepth, d.source);
                    context.cmd.DrawProcedural(Matrix4x4.identity, d.copy, 0, MeshTopology.Triangles, 3, 1);
                    foreach (var draw in d.draws)
                        if (draw.renderer && draw.material) context.cmd.DrawRenderer(draw.renderer, draw.material, draw.submesh, draw.pass);
                });
            }
        }
    }
}
