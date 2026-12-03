using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;

namespace Yamo.Rendering
{
    /// <summary>
    /// Opt-in adapter for NiloToon's material stencil in URP Deferred+.
    /// Uses the installed shader unchanged. Face/hair chains run after deferred's
    /// opaque stencil override; their original relative queues and alpha stay intact.
    /// Temporary materials are owned by this component, never by the source assets.
    /// </summary>
    [ExecuteAlways, DisallowMultipleComponent]
    [AddComponentMenu("YAMO/Rendering/NiloToon Deferred Stencil Companion")]
    public sealed class NiloToonDeferredStencilCompanion : MonoBehaviour
    {
        [Serializable]
        public sealed class Binding
        {
            public Renderer renderer;
            public Material[] sources;
            public Redraw[] redraws = Array.Empty<Redraw>();
            public IEnumerable<Material> AllSources => sources.Concat((redraws ?? Array.Empty<Redraw>()).Select(d => d.source));
        }

        [Serializable]
        public sealed class Redraw
        {
            public NiloToon.NiloToonURP.NiloToonRendererRedrawer owner;
            public int index;
            public Material source;
            public bool IsDrawing(Renderer renderer) => owner && owner.isActiveAndEnabled && Entry != null && Entry.enabled &&
                (!owner.deactivateWithRenderer || renderer.enabled) && (!owner.deactivateWhenRendererIsNotVisible || renderer.isVisible);
            public NiloToon.NiloToonURP.NiloToonRendererRedrawer.DrawData Entry =>
                owner && index >= 0 && index < owner.DrawList.Count ? owner.DrawList[index] : null;
        }

        [SerializeField] private List<Binding> bindings = new List<Binding>();
        [SerializeField, Range(2501, 4000)] private int firstQueue = 2501;
        [NonSerialized] private readonly Dictionary<Material, Material> copies = new Dictionary<Material, Material>();
        [NonSerialized] private readonly Dictionary<int, int> references = new Dictionary<int, int>();
        [NonSerialized] private readonly List<int> leases = new List<int>();
        private static readonly HashSet<int> UsedReferences = new HashSet<int>();
        // Opt-in list for auxiliary renderer passes; no scene/project-wide search.
        internal static readonly HashSet<NiloToonDeferredStencilCompanion> Active = new();
        public IReadOnlyList<Binding> Bindings => bindings;
        public int WorkingMaterialCount => copies.Count;
        public int StencilGroupCount => leases.Count;
        public static int AvailableStencilGroupCount => 7 - UsedReferences.Count;

        private static bool IsNilo(Material m) => m && m.shader &&
            m.shader.name.Contains("NiloToon") && m.HasProperty("_StencilRef") &&
            m.HasProperty("_StencilComp") && m.HasProperty("_StencilPass");

        private static bool UsesStencil(Material m) => IsNilo(m) &&
            m.GetFloat("_StencilRef") != 0 && m.GetFloat("_StencilComp") != 0 &&
            (m.GetFloat("_StencilComp") != 8 || m.GetFloat("_StencilPass") != 0);

        // Accept canonical source arrays from the editor analyzer. Never capture
        // another rebuild's temporary materials as the next source-of-truth.
        public void ConfigureBindings(IEnumerable<Binding> sourceBindings)
        {
            var next = sourceBindings.Select(b => new Binding
            {
                renderer = b.renderer,
                redraws = b.redraws,
                sources = b.sources == null ? null : (Material[])b.sources.Clone()
            }).ToList();
            Restore();
            bindings = next;
            if (isActiveAndEnabled) Rebuild();
        }

        private void OnEnable()
        {
            Active.Add(this);
            if (bindings.Count == 0) ConfigureFromChildren();
            else Rebuild();
        }
        private void OnDisable() { Active.Remove(this); Restore(); }
        private void OnDestroy() { Active.Remove(this); Restore(); }

        [ContextMenu("Find stencil renderers below this character")]
        public void ConfigureFromChildren()
        {
            Restore();
            bindings.Clear();
            foreach (var r in GetComponentsInChildren<Renderer>(true))
            {
                // Do not capture another character adapter's temporary materials.
                if (r.GetComponentInParent<NiloToonDeferredStencilCompanion>(true) != this) continue;
                var materials = r.sharedMaterials;
                var redraws = r.GetComponents<NiloToon.NiloToonURP.NiloToonRendererRedrawer>()
                    .SelectMany(owner => owner.DrawList.Select((entry, index) => new Redraw
                    { owner = owner, index = index, source = entry?.sharedMaterial }))
                    .Where(d => UsesStencil(d.source)).ToArray();
                if (materials.Any(UsesStencil) || redraws.Length > 0)
                    bindings.Add(new Binding { renderer = r, sources = materials, redraws = redraws });
            }
            if (isActiveAndEnabled) Rebuild();
        }

        [ContextMenu("Rebuild from source materials")]
        public void Rebuild()
        {
            Restore();
            if (!isActiveAndEnabled || bindings.Count == 0) return;
            var sources = bindings.Where(b => b.renderer && b.sources != null)
                .SelectMany(b => b.AllSources).Where(m => m).Distinct().ToArray();
            if (sources.Length == 0) return;
            if (sources.Any(m => !IsNilo(m)))
            {
                Debug.LogError("NiloToon stencil adapter: mixed/unsupported shader in a selected renderer. No changes applied.", this);
                return;
            }
            var groups = sources.Where(UsesStencil).Select(m => (int)m.GetFloat("_StencilRef")).Distinct().OrderBy(v => v).ToArray();
            // URP deferred owns bits 4-7. Exclude motion-vector bit 0 too.
            // Lease even values globally across enabled companion components.
            var free = Enumerable.Range(1, 7).Select(i => i * 2).Where(i => !UsedReferences.Contains(i)).ToArray();
            int minimum = sources.Min(m => m.renderQueue);
            int offset = Mathf.Max(0, firstQueue - minimum);
            if (groups.Length > free.Length || sources.Max(m => m.renderQueue) + offset > 5000)
            {
                Debug.LogError("NiloToon stencil adapter: stencil group/queue capacity exceeded. Sources retained; no partial adaptation.", this);
                return;
            }
            try
            {
                for (int i = 0; i < groups.Length; i++)
                {
                    references.Add(groups[i], free[i]);
                    UsedReferences.Add(free[i]); leases.Add(free[i]);
                }
                foreach (var source in sources)
                {
                    var copy = new Material(source)
                    {
                        name = source.name + " [Deferred stencil working copy]",
                        hideFlags = HideFlags.DontSave,
                        renderQueue = source.renderQueue + offset
                    };
                    if (UsesStencil(source)) copy.SetFloat("_StencilRef", references[(int)source.GetFloat("_StencilRef")]);
                    copies.Add(source, copy);
                }
                foreach (var binding in bindings)
                    if (binding.renderer && binding.sources != null)
                    {
                        binding.renderer.sharedMaterials = binding.sources.Select(m => m ? copies[m] : null).ToArray();
                        foreach (var d in binding.redraws ?? Array.Empty<Redraw>())
                            if (d.Entry != null && d.Entry.sharedMaterial == d.source)
                                d.Entry.sharedMaterial = copies[d.source];
                    }
            }
            catch
            {
                Restore();
                throw;
            }
        }

        // Only undo assignments that we still own. External replacements survive.
        public void Restore()
        {
            foreach (var binding in bindings)
            {
                if (!binding.renderer || binding.sources == null) continue;
                foreach (var d in binding.redraws ?? Array.Empty<Redraw>())
                    if (d.Entry != null && d.source && copies.TryGetValue(d.source, out var assigned) && d.Entry.sharedMaterial == assigned)
                        d.Entry.sharedMaterial = d.source;
                var current = binding.renderer.sharedMaterials;
                bool changed = false;
                for (int i = 0; i < current.Length && i < binding.sources.Length; i++)
                    if (binding.sources[i] && copies.TryGetValue(binding.sources[i], out var copy) && current[i] == copy)
                    { current[i] = binding.sources[i]; changed = true; }
                if (changed) binding.renderer.sharedMaterials = current;
            }
            foreach (var copy in copies.Values)
                if (copy) { if (Application.isPlaying) Destroy(copy); else DestroyImmediate(copy); }
            copies.Clear(); references.Clear();
            foreach (int lease in leases) UsedReferences.Remove(lease);
            leases.Clear();
        }
    }
}
