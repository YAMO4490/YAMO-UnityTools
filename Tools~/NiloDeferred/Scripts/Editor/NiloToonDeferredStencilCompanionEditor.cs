using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace Yamo.Rendering.Editor
{
    // Serialize original material references, never transient working copies.
    [InitializeOnLoad]
    internal static class NiloStencilCompanionSerialization
    {
        static NiloStencilCompanionSerialization()
        {
            EditorSceneManager.sceneSaving += BeforeSave;
            EditorSceneManager.sceneSaved += AfterSave;
            AssemblyReloadEvents.beforeAssemblyReload += RestoreAll;
            Undo.undoRedoPerformed += RebuildAll;
            EditorApplication.playModeStateChanged += state =>
            {
                if (state == PlayModeStateChange.ExitingEditMode || state == PlayModeStateChange.ExitingPlayMode) RestoreAll();
                if (state == PlayModeStateChange.EnteredEditMode || state == PlayModeStateChange.EnteredPlayMode) RebuildAll();
            };
            // Also handles reopening/reloading while domain reload is disabled.
            EditorApplication.delayCall += RebuildAll;
        }

        private static NiloToonDeferredStencilCompanion[] All() =>
            Resources.FindObjectsOfTypeAll<NiloToonDeferredStencilCompanion>()
                .Where(c => c && c.gameObject.scene.IsValid() && !EditorUtility.IsPersistent(c)).ToArray();
        private static void RestoreAll() { foreach (var c in All()) c.Restore(); }
        private static void RebuildAll() { foreach (var c in All()) if (c.isActiveAndEnabled) c.Rebuild(); }
        private static void BeforeSave(Scene scene, string path)
        { foreach (var c in All()) if (c.gameObject.scene == scene) c.Restore(); }
        private static void AfterSave(Scene scene)
        { foreach (var c in All()) if (c.gameObject.scene == scene && c.isActiveAndEnabled) c.Rebuild(); }
    }

    [CustomEditor(typeof(NiloToonDeferredStencilCompanion))]
    public sealed class NiloToonDeferredStencilCompanionEditor : UnityEditor.Editor
    {
        public override void OnInspectorGUI()
        {
            serializedObject.Update();
            EditorGUILayout.HelpBox("Keeps the official NiloToon shader and source materials. Only working copies receive stencil/queue corrections. After changing source material settings, use Rebuild. Up to seven distinct stencil groups across active companions.", MessageType.Info);
            EditorGUI.BeginChangeCheck();
            DrawPropertiesExcluding(serializedObject, "m_Script");
            bool changed = EditorGUI.EndChangeCheck();
            serializedObject.ApplyModifiedProperties();
            var companion = (NiloToonDeferredStencilCompanion)target;
            if (changed) companion.Rebuild();
            if (GUILayout.Button("Find stencil renderers under this character"))
            {
                Undo.RecordObject(companion, "Configure NiloToon stencil companion");
                companion.ConfigureFromChildren(); EditorUtility.SetDirty(companion);
                EditorSceneManager.MarkSceneDirty(companion.gameObject.scene);
            }
            if (GUILayout.Button("Rebuild from source materials")) companion.Rebuild();
            EditorGUILayout.LabelField("Working materials", companion.WorkingMaterialCount.ToString());
        }
    }
}
