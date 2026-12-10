using System.Collections.Generic;
using System.Linq;
using UnityEditor;
using UnityEngine;

namespace YAMO.UnityTools.Editor
{
    /// <summary>Explicit texture/color rules: never infer a toggle from a property name.</summary>
    public static class NiloEmptyTextureCleanup
    {
        private sealed class Rule
        {
            public string Toggle, Keyword, Color;
            public string[] Textures;
            public Rule(string toggle, string keyword, string color, params string[] textures)
            { Toggle = toggle; Keyword = keyword; Color = color; Textures = textures; }
        }

        private static IEnumerable<Rule> Rules()
        {
            for (int i = 1; i <= 10; i++)
                yield return new Rule($"_BaseMapStackingLayer{i}Enable", $"_BASEMAP_STACKING_LAYER{i}",
                    $"_BaseMapStackingLayer{i}TintColor", $"_BaseMapStackingLayer{i}Tex", $"_BaseMapStackingLayer{i}MaskTex");
            for (int i = 1; i <= 2; i++)
                yield return new Rule($"_UseGenericMatCap{i}", $"_GENERIC_MATCAP{i}", $"_GenericMatCap{i}Color",
                    $"_GenericMatCap{i}Map", $"_GenericMatCap{i}Mask", $"_GenericMatCap{i}BumpMap");
            yield return new Rule("_UseMatCapAlphaBlend", "_MATCAP_BLEND", "_MatCapAlphaBlendTintColor", "_MatCapAlphaBlendMap", "_MatCapAlphaBlendMaskMap");
            yield return new Rule("_UseMatCapAdditive", "_MATCAP_ADD", "_MatCapAdditiveColor", "_MatCapAdditiveMap", "_MatCapAdditiveMaskMap");
            yield return new Rule("_UseEmission", "_EMISSION", "_EmissionColor", "_EmissionMap", "_EmissionMaskMap", "_EmissionAnimTintRampMap");
            yield return new Rule("_UseSpecular", "_SPECULARHIGHLIGHTS", "_SpecularColor", "_SpecularMap", "_SpecularColorTintMap");
            yield return new Rule("_UseGenericRimLight3D", "_GENERIC_RIMLIGHT3D", "_GenericRimLight3DColor", "_GenericRimLight3DColorTex");
            yield return new Rule("_UseOutlineTintColorMap", "_OUTLINETINTCOLORMAP", "_OutlineTintColor", "_OutlineTintColorMap");
            yield return new Rule("_UseOverrideShadowColorByTexture", "_OVERRIDE_SHADOWCOLOR_BY_TEXTURE", "_OverrideShadowColorTexTintColor", "_OverrideShadowColorTex", "_OverrideShadowColorMaskMap");
            yield return new Rule("_UseOverrideOutlineColorByTexture", "_OVERRIDE_OUTLINECOLOR_BY_TEXTURE", "_OverrideOutlineColorTexTintColor", "_OverrideOutlineColorTex");
        }

        // RGB only; alpha is preserved and does not determine whether the tint is white.
        private static bool IsWhite(Color c) => Mathf.Approximately(c.r, 1f)
            && Mathf.Approximately(c.g, 1f) && Mathf.Approximately(c.b, 1f);

        public static string Apply(GameObject root)
        {
            if (root == null) return "아바타를 선택해주세요.";
            if (EditorApplication.isPlayingOrWillChangePlaymode || EditorApplication.isCompiling)
                return "Play Mode 또는 컴파일 중에는 실행할 수 없습니다.";
            var materials = new HashSet<Material>(root.GetComponentsInChildren<Renderer>(true)
                .SelectMany(r => r.sharedMaterials).Where(m => m != null && m.shader != null
                    && m.shader.name == NiloToonConvertCore.NiloToonCharacterShaderName));
            var lines = new List<string>();
            int changedMaterials = 0, changedFeatures = 0;
            Undo.IncrementCurrentGroup();
            int group = Undo.GetCurrentGroup();
            Undo.SetCurrentGroupName("NiloToon 빈 텍스처·백색 기능 비활성화");
            try
            {
                foreach (var material in materials)
                {
                    var matches = Rules().Where(rule => material.HasProperty(rule.Toggle)
                        && material.HasProperty(rule.Color) && rule.Textures.All(material.HasProperty)
                        && (material.GetFloat(rule.Toggle) > 0.5f || material.IsKeywordEnabled(rule.Keyword))
                        && rule.Textures.All(t => material.GetTexture(t) == null)
                        && IsWhite(material.GetColor(rule.Color))).ToList();
                    if (matches.Count == 0) continue;
                    Undo.RecordObject(material, "NiloToon 빈 텍스처·백색 기능 비활성화");
                    foreach (var rule in matches)
                    {
                        material.SetFloat(rule.Toggle, 0f);
                        material.DisableKeyword(rule.Keyword);
                        lines.Add($"{material.name}: {rule.Toggle} OFF");
                    }
                    EditorUtility.SetDirty(material);
                    changedMaterials++;
                    changedFeatures += matches.Count;
                }
            }
            finally { Undo.CollapseUndoOperations(group); }
            lines.Insert(0, $"NiloToon {materials.Count}개 검사 / 머테리얼 {changedMaterials}개 변경 / 기능 {changedFeatures}개 OFF (Undo 가능)");
            return string.Join("\n", lines);
        }
    }
}
