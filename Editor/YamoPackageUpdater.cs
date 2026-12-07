using System;
using System.Diagnostics;
using System.IO;
using System.Threading.Tasks;
using UnityEditor;
using UnityEditor.PackageManager;
using UnityEditor.PackageManager.Requests;
using UnityEngine;
using Debug = UnityEngine.Debug;
using PackageInfo = UnityEditor.PackageManager.PackageInfo;

namespace YAMO.UnityTools.Editor
{
    /// <summary>Explicit, non-destructive updates for Git checkouts and UPM Git installs.</summary>
    public sealed class YamoPackageUpdater : EditorWindow
    {
        private const string PackageName = "com.yamo.unitytools";
        private PackageInfo package;
        private string root, localCommit, remoteCommit, remoteVersion, source, branch;
        private string message = "최신 버전 확인을 눌러 주세요.";
        private bool busy, checkout, checkedRemote;
        private AddRequest addRequest;

        [MenuItem("Tools/YAMO/업데이트 확인")]
        public static void Open()
        {
            GetWindow<YamoPackageUpdater>("YAMO 업데이트").minSize = new Vector2(540, 300);
        }

        private void OnEnable()
        {
            package = PackageInfo.FindForAssembly(typeof(YamoPackageUpdater).Assembly);
            root = package == null ? null : package.resolvedPath;
            checkout = root != null && (Directory.Exists(Path.Combine(root, ".git")) || File.Exists(Path.Combine(root, ".git")));
        }

        private void OnGUI()
        {
            EditorGUILayout.LabelField("YAMO Unity Tools 업데이트", EditorStyles.boldLabel);
            EditorGUILayout.LabelField("설치 버전", package == null ? "알 수 없음" : package.version);
            EditorGUILayout.LabelField("설치 방식", checkout ? "Git 작업 복사본" : package == null ? "알 수 없음" : package.source.ToString());
            EditorGUILayout.LabelField("현재 커밋", Short(localCommit));
            EditorGUILayout.LabelField("최신 커밋", Short(remoteCommit));
            if (!string.IsNullOrEmpty(remoteVersion)) EditorGUILayout.LabelField("원격 버전", remoteVersion);
            if (!string.IsNullOrEmpty(source)) EditorGUILayout.SelectableLabel(source, GUILayout.Height(20));
            EditorGUILayout.HelpBox(message, MessageType.Info);
            using (new EditorGUI.DisabledScope(busy || EditorApplication.isCompiling || EditorApplication.isPlayingOrWillChangePlaymode))
            {
                if (GUILayout.Button("Git에서 최신 버전 확인")) CheckLatest();
                using (new EditorGUI.DisabledScope(!checkedRemote || localCommit == remoteCommit))
                    if (GUILayout.Button("확인한 버전으로 업데이트")) UpdatePackage();
            }
            EditorGUILayout.HelpBox("작업 복사본은 현재 브랜치의 upstream을 확인합니다. 로컬 수정이 있거나 브랜치가 갈라졌으면 업데이트하지 않습니다. Git 패키지는 설치 URL의 브랜치/태그를 확인하며, 업데이트 후 확인한 커밋으로 고정됩니다.", MessageType.None);
        }

        private static string Short(string value) => string.IsNullOrEmpty(value) ? "—" : value.Substring(0, Math.Min(12, value.Length));

        private async void CheckLatest()
        {
            busy = true;
            checkedRemote = false;
            remoteCommit = remoteVersion = null;
            message = "원격 Git을 확인하는 중…";
            try
            {
                OnEnable();
                if (package == null) throw new InvalidOperationException("설치된 YAMO 패키지를 찾지 못했습니다.");
                if (checkout)
                {
                    branch = await Git(root, "symbolic-ref --quiet --short HEAD");
                    string upstream = await Git(root, "rev-parse --abbrev-ref --symbolic-full-name @{u}");
                    string remote = await Git(root, "config --get " + Quote("branch." + branch + ".remote"));
                    string merge = await Git(root, "config --get " + Quote("branch." + branch + ".merge"));
                    if (remote == ".") throw new InvalidOperationException("원격 upstream 브랜치가 필요합니다.");
                    source = await Git(root, "remote get-url " + Quote(remote));
                    localCommit = await Git(root, "rev-parse HEAD");
                    await Git(root, "fetch --no-tags " + Quote(remote) + " " + Quote(merge));
                    remoteCommit = await Git(root, "rev-parse FETCH_HEAD");
                    remoteVersion = JsonUtility.FromJson<VersionInfo>(await Git(root, "show " + remoteCommit + ":package.json")).version;
                    source = upstream;
                }
                else if (package.source == PackageSource.Git)
                {
                    // packageId contains the original Git URL, including ?path and #revision.
                    source = package.packageId.Substring((PackageName + "@").Length);
                    string prefsKey = "YAMO.Update." + Application.dataPath;
                    if (EditorPrefs.GetString(prefsKey + ".installed") == source)
                        source = EditorPrefs.GetString(prefsKey + ".tracking", source);
                    SplitGitUrl(source, out string repository, out string revision);
                    string refs = await Git(root, "ls-remote " + Quote(repository) + " " + Quote(revision) + " " + Quote(revision + "^{}"));
                    remoteCommit = ParseRemoteCommit(refs);
                    localCommit = package.git.hash;
                }
                else throw new InvalidOperationException("Git 설치 또는 .git이 있는 작업 복사본에서 사용할 수 있습니다.");
                checkedRemote = true;
                message = localCommit == remoteCommit ? "현재 최신 커밋입니다." : "새 커밋을 확인했습니다. 업데이트 버튼으로 적용할 수 있습니다.";
            }
            catch (Exception e) { message = "확인 실패: " + e.Message; }
            finally { busy = false; if (this != null) Repaint(); }
        }

        private async void UpdatePackage()
        {
            if (!checkedRemote || busy) return;
            if (!EditorUtility.DisplayDialog("YAMO 업데이트", "확인한 커밋 " + Short(remoteCommit) + "을 적용합니다. 적용 후 스크립트가 다시 컴파일됩니다.", "업데이트", "취소")) return;
            busy = true;
            try
            {
                if (checkout)
                {
                    // Revalidate immediately before mutation; never stash, reset or force checkout.
                    if (!string.IsNullOrEmpty(await Git(root, "status --porcelain --untracked-files=all")))
                        throw new InvalidOperationException("로컬 수정 또는 새 파일이 있습니다. 먼저 커밋하거나 별도로 보관한 뒤 다시 시도하세요.");
                    if (await Git(root, "symbolic-ref --quiet --short HEAD") != branch || await Git(root, "rev-parse HEAD") != localCommit)
                        throw new InvalidOperationException("확인 후 브랜치/커밋이 변경되었습니다. 최신 버전을 다시 확인하세요.");
                    await Git(root, "merge-base --is-ancestor HEAD " + remoteCommit);
                    await Git(root, "merge --ff-only " + remoteCommit);
                    checkedRemote = false;
                    message = "업데이트 완료. Unity가 변경된 스크립트를 가져옵니다.";
                    Debug.Log("[YAMO] " + message);
                    AssetDatabase.Refresh();
                }
                else
                {
                    string url = source.Split('#')[0] + "#" + remoteCommit;
                    string prefsKey = "YAMO.Update." + Application.dataPath;
                    EditorPrefs.SetString(prefsKey + ".tracking", source);
                    EditorPrefs.SetString(prefsKey + ".installed", url);
                    addRequest = Client.Add(url);
                    EditorApplication.update += PollAdd;
                    message = "Package Manager에서 업데이트 중…";
                    return;
                }
            }
            catch (Exception e) { message = "업데이트 중단: " + e.Message; }
            finally { if (addRequest == null) busy = false; if (this != null) Repaint(); }
        }

        private void PollAdd()
        {
            if (!addRequest.IsCompleted) return;
            message = addRequest.Status == StatusCode.Success ? "업데이트 완료." : "업데이트 실패: " + addRequest.Error.message;
            Debug.Log("[YAMO] " + message);
            EditorApplication.update -= PollAdd;
            addRequest = null;
            busy = false;
            checkedRemote = false;
            OnEnable();
            if (this != null) Repaint();
        }

        internal static void SplitGitUrl(string url, out string repository, out string revision)
        {
            int hash = url.IndexOf('#');
            revision = hash < 0 ? "HEAD" : url.Substring(hash + 1);
            repository = hash < 0 ? url : url.Substring(0, hash);
            int query = repository.IndexOf('?');
            if (query >= 0) repository = repository.Substring(0, query);
            if (repository.StartsWith("git+", StringComparison.Ordinal)) repository = repository.Substring(4);
            if (string.IsNullOrEmpty(revision)) revision = "HEAD";
        }

        internal static string ParseRemoteCommit(string refs)
        {
            string commit = null;
            foreach (string line in refs.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries))
            {
                string[] parts = line.Split(new[] { '\t', ' ' }, StringSplitOptions.RemoveEmptyEntries);
                if (parts.Length != 2) continue;
                if (commit != null && commit != parts[0] && !parts[1].EndsWith("^{}", StringComparison.Ordinal))
                    throw new InvalidOperationException("브랜치와 태그가 모호합니다. 설치 URL에 refs/heads/ 또는 refs/tags/를 지정하세요.");
                commit = parts[0];
            }
            if (commit == null) throw new InvalidOperationException("원격 참조를 찾지 못했습니다. 고정 커밋 URL은 추적 브랜치 URL로 변경해야 최신 버전을 확인할 수 있습니다.");
            return commit;
        }

        private static string Quote(string value)
        {
            if (value.IndexOfAny(new[] { '"', '\r', '\n', '\0' }) >= 0 || value.StartsWith("-", StringComparison.Ordinal))
                throw new InvalidOperationException("지원하지 않는 Git 인수입니다.");
            return "\"" + value + "\"";
        }

        private static async Task<string> Git(string directory, string arguments)
        {
            using (var process = new Process())
            {
                process.StartInfo = new ProcessStartInfo("git", arguments)
                {
                    WorkingDirectory = directory, UseShellExecute = false, CreateNoWindow = true,
                    RedirectStandardOutput = true, RedirectStandardError = true
                };
                process.StartInfo.EnvironmentVariables["GIT_TERMINAL_PROMPT"] = "0";
                process.StartInfo.EnvironmentVariables["GCM_INTERACTIVE"] = "Never";
                process.Start();
                Task<string> output = process.StandardOutput.ReadToEndAsync();
                Task<string> error = process.StandardError.ReadToEndAsync();
                Task completion = Task.Run(() => process.WaitForExit());
                if (await Task.WhenAny(completion, Task.Delay(60000)) != completion)
                {
                    try { process.Kill(); } catch (InvalidOperationException) { }
                    await completion;
                    throw new TimeoutException("Git 응답 시간 초과. 네트워크와 Git 인증을 확인하세요.");
                }
                string result = await output;
                string details = await error;
                if (process.ExitCode != 0) throw new InvalidOperationException("git " + arguments + "\n" + details.Trim());
                return result.Trim();
            }
        }

        [Serializable] private sealed class VersionInfo { public string version = string.Empty; }
    }
}
