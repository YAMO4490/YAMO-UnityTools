using System;
using System.Reflection;
using NUnit.Framework;

namespace YAMO.UnityTools.Editor.Tests
{
    public sealed class YamoPackageUpdaterTests
    {
        private static MethodInfo Method(string name) => typeof(YamoPackageUpdater)
            .GetMethod(name, BindingFlags.Static | BindingFlags.NonPublic);

        [TestCase("https://host/repo.git?path=Packages/tools#main", "https://host/repo.git", "main")]
        [TestCase("git+https://host/repo.git", "https://host/repo.git", "HEAD")]
        [TestCase("ssh://git@host/repo.git#refs/tags/v1", "ssh://git@host/repo.git", "refs/tags/v1")]
        public void SeparatesRepositoryPathAndRevision(string url, string repository, string revision)
        {
            object[] args = { url, null, null };
            Method("SplitGitUrl").Invoke(null, args);
            Assert.AreEqual(repository, args[1]);
            Assert.AreEqual(revision, args[2]);
        }

        [Test]
        public void AnnotatedTagUsesPeeledCommit()
        {
            Assert.AreEqual("bbbb", Method("ParseRemoteCommit").Invoke(null,
                new object[] { "aaaa\trefs/tags/v1\nbbbb\trefs/tags/v1^{}\n" }));
        }

        [TestCase("")]
        [TestCase("aaaa\trefs/heads/main\nbbbb\trefs/tags/main")]
        public void MissingOrAmbiguousRemoteCannotBeApplied(string refs)
        {
            var error = Assert.Throws<TargetInvocationException>(() =>
                Method("ParseRemoteCommit").Invoke(null, new object[] { refs }));
            Assert.IsInstanceOf<InvalidOperationException>(error.InnerException);
        }
    }
}
