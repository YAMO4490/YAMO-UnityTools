using System;
using System.Collections.Generic;
using System.Linq;
using UnityEditor;
using UnityEngine;

namespace YAMO.UnityTools.Editor
{
    /// <summary>
    /// Unity draws every material beyond subMeshCount on the LAST submesh again.
    /// FBX cannot encode this renderer-only relationship: export base slots only,
    /// then restore the source material array on the final prefab renderer.
    /// No source material, geometry, slot order or shader setting is rewritten.
    /// </summary>
    public static class AvatarBakeMaterialSlots
    {
        public static Material[] GetBaseMaterials(Renderer renderer)
        {
            if (renderer == null) throw new ArgumentNullException(nameof(renderer));
            var mesh = FbxMaterialSlotChecker.GetMesh(renderer);
            if (mesh == null) return renderer.sharedMaterials;
            var materials = renderer.sharedMaterials;
            if (materials.Length < mesh.subMeshCount)
                throw new InvalidOperationException("Missing base material slots: " + renderer.name);
            return materials.Take(mesh.subMeshCount).ToArray();
        }

        public static bool ValidateOverlayAssets(GameObject root, Action<string> error)
        {
            foreach (var renderer in root.GetComponentsInChildren<Renderer>(true))
            {
                var mesh = FbxMaterialSlotChecker.GetMesh(renderer);
                if (mesh == null) continue;
                var materials = renderer.sharedMaterials;
                for (int i = mesh.subMeshCount; i < materials.Length; i++)
                    if (materials[i] != null && !EditorUtility.IsPersistent(materials[i]))
                    {
                        error?.Invoke($"Additional material slot must reference a saved material asset: {renderer.name}[{i}] ({materials[i].name}).");
                        return false;
                    }
            }
            return true;
        }

        public static int RestoreOverlays(GameObject source,
            IDictionary<Transform, Transform> transformMap, Action<string> info)
        {
            int restored = 0;
            foreach (var original in source.GetComponentsInChildren<Renderer>(true))
            {
                var mesh = FbxMaterialSlotChecker.GetMesh(original);
                if (mesh == null) continue;
                var materials = original.sharedMaterials;
                int extraCount = materials.Length - mesh.subMeshCount;
                if (extraCount <= 0) continue;
                if (!transformMap.TryGetValue(original.transform, out var mapped))
                    throw new InvalidOperationException("Missing overlay renderer transform: " + original.name);

                // A model importer can change a mesh renderer's type; never guess
                // between multiple mesh renderers on the same mapped transform.
                var candidates = mapped.GetComponents<Renderer>()
                    .Where(r => FbxMaterialSlotChecker.GetMesh(r) != null).ToArray();
                if (candidates.Length != 1)
                    throw new InvalidOperationException("Ambiguous/missing overlay target renderer: " + original.name);
                var target = candidates[0];
                var targetMesh = FbxMaterialSlotChecker.GetMesh(target);
                if (targetMesh.subMeshCount != mesh.subMeshCount ||
                    target.sharedMaterials.Length != mesh.subMeshCount)
                    throw new InvalidOperationException($"Base submesh layout changed before overlay restoration: {original.name}.");
                // Keep duplicate materials and null extra slots exactly as authored.
                target.sharedMaterials = materials.ToArray();
                PrefabUtility.RecordPrefabInstancePropertyModifications(target);
                EditorUtility.SetDirty(target);
                restored += extraCount;
                info?.Invoke($"Additional draw slots restored: {original.name} — base {mesh.subMeshCount} + extra {extraCount}, last submesh {mesh.subMeshCount - 1}.");
            }
            return restored;
        }
    }
}
