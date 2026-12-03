#if UNITY_6000_0_OR_NEWER
using System;
using System.Collections.Generic;
using System.IO;
using UnityEditor;
using UnityEditor.PackageManager;
using UnityEngine;

namespace YAMO.UnityTools.Editor
{
    internal static class DeferredBackendInstaller
    {
        const string Root = "Assets/NiloToonURP/YAMO_Custom";
        static readonly string[] Files = {
            "Rendering/CopyHairShadowDepth.shader", "Rendering/CopyNiloCharacterMask.shader",
            "Scripts/Editor/NiloToonDeferredAvatarSetup.cs", "Scripts/Editor/NiloToonDeferredStencilCompanionEditor.cs",
            "Scripts/Runtime/NiloToonDeferredStencilCompanion.cs", "Scripts/Runtime/NiloToonTransparentHairDepth.cs",
            "Scripts/Runtime/NiloToonTransparentHairDepthFeature.cs", "Scripts/Runtime/NiloToonCharacterMaskCompanionFeature.cs"
        };

        internal static void Install()
        {
            if (!Shader.Find("Universal Render Pipeline/NiloToon/NiloToon_Character") || !AssetDatabase.IsValidFolder("Assets/NiloToonURP"))
                throw new InvalidOperationException("NiloToon URP를 먼저 설치하세요.");
            var package = UnityEditor.PackageManager.PackageInfo.FindForAssembly(typeof(DeferredBackendInstaller).Assembly);
            if (package == null) throw new InvalidOperationException("YAMO 패키지 위치를 확인할 수 없습니다.");
            string source = Path.Combine(package.resolvedPath, "Tools~/NiloDeferred");
            var additions = new List<string>();
            foreach (string relative in Files)
                foreach (string path in new[] { relative + ".meta", relative })
                {
                    string from = Path.Combine(source, path);
                    string to = Path.Combine(Root, path);
                    if (!File.Exists(from)) throw new FileNotFoundException("보강 배포 파일 누락", from);
                    if (path.EndsWith(".meta", StringComparison.Ordinal))
                    {
                        string guidLine = Array.Find(File.ReadAllLines(from), line => line.StartsWith("guid: ", StringComparison.Ordinal));
                        if (guidLine == null) throw new IOException("GUID가 없는 배포 파일: " + from);
                        string asset = Root + "/" + relative;
                        string existing = AssetDatabase.GUIDToAssetPath(guidLine.Substring(6).Trim());
                        if (!string.IsNullOrEmpty(existing) && existing != asset)
                            throw new IOException("보강 파일이 다른 경로에 있습니다: " + existing);
                        if (File.Exists(to) && Array.Exists(File.ReadAllLines(to), line => line.Trim() == guidLine.Trim())) continue;
                    }
                    if (!File.Exists(to)) additions.Add(path);
                    else if (File.ReadAllText(to).Replace("\r\n", "\n") != File.ReadAllText(from).Replace("\r\n", "\n"))
                        throw new IOException("기존 보강 파일을 확인하세요: " + to);
                }
            if (additions.Count == 0) throw new InvalidOperationException("보강 파일의 컴파일 상태를 확인하세요.");
            AssetDatabase.StartAssetEditing();
            var created = new List<string>();
            try
            {
                foreach (string relative in additions)
                {
                    string path = Path.Combine(Root, relative);
                    Directory.CreateDirectory(Path.GetDirectoryName(path));
                    File.Copy(Path.Combine(source, relative), path);
                    created.Add(path);
                }
            }
            catch
            {
                foreach (string path in created) File.Delete(path);
                throw;
            }
            finally { AssetDatabase.StopAssetEditing(); }
            AssetDatabase.Refresh();
        }
    }
}
#endif
