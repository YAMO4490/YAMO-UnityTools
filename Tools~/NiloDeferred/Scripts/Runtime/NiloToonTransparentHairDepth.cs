using System.Collections.Generic;
using UnityEngine;

namespace Yamo.Rendering
{
    /// <summary>Opt-in occluder for NiloToon's sampled depth, not camera raster depth.</summary>
    [ExecuteAlways, DisallowMultipleComponent]
    [AddComponentMenu("YAMO/Rendering/NiloToon Transparent Hair Depth")]
    public sealed class NiloToonTransparentHairDepth : MonoBehaviour
    {
        internal static readonly HashSet<NiloToonTransparentHairDepth> Active = new();
        public bool generatedBySetup;
        public int[] materialSlots;
        public NiloToonDeferredStencilCompanion.Redraw[] redrawSlots;
        public Renderer Target => GetComponent<Renderer>();
        void OnEnable() => Active.Add(this);
        void OnDisable() => Active.Remove(this);
        void OnDestroy() => Active.Remove(this);
    }
}
