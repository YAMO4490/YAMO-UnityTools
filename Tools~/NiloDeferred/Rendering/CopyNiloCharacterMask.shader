Shader "Hidden/YAMO/NiloToon/Copy Character Mask"
{
    SubShader
    {
        Tags { "RenderPipeline"="UniversalPipeline" }
        Pass
        {
            ZWrite On ZTest Always Cull Off
            HLSLPROGRAM
            #pragma vertex Vert
            #pragma fragment Frag
            #pragma multi_compile_instancing
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
            TEXTURE2D_X(_NiloToonPrepassBufferTex);
            TEXTURE2D_X_FLOAT(_NiloToonPrepassBufferDepthTex);
            struct Varyings
            {
                float4 positionCS : SV_POSITION;
                float2 uv : TEXCOORD0;
                UNITY_VERTEX_OUTPUT_STEREO
            };
            struct Output { float4 color : SV_Target; float depth : SV_Depth; };
            Varyings Vert(uint vertexID : SV_VertexID)
            {
                Varyings o;
                UNITY_INITIALIZE_VERTEX_OUTPUT_STEREO(o);
                o.positionCS = GetFullScreenTriangleVertexPosition(vertexID);
                o.uv = GetFullScreenTriangleTexCoord(vertexID);
                return o;
            }
            Output Frag(Varyings input)
            {
                UNITY_SETUP_STEREO_EYE_INDEX_POST_VERTEX(input);
                Output o;
                o.color = SAMPLE_TEXTURE2D_X_LOD(_NiloToonPrepassBufferTex, sampler_PointClamp, input.uv, 0);
                o.depth = SAMPLE_TEXTURE2D_X_LOD(_NiloToonPrepassBufferDepthTex, sampler_PointClamp, input.uv, 0).r;
                return o;
            }
            ENDHLSL
        }
    }
}
